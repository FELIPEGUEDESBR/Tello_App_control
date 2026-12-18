"""DJI Tello - Estação de Controle PC.
"""

import logging
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox

import cv2
import numpy as np
from djitellopy import Tello
from PIL import Image, ImageTk

log = logging.getLogger("tello_app")

# ----------------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------------
# djitellopy >= 2.5 entrega frames em RGB. Se as cores ficarem trocadas
# (rosto azulado), mude para False (versões antigas entregam BGR).
FRAME_EH_RGB = True

LARGURA, ALTURA = 800, 600  # exibição e gravação (proporção 4:3)
MIDIA_DIR = "tello_midia"  # pasta de fotos e vídeos

VELOCIDADES = {1: ("Lento", 25), 2: ("Normal", 50), 3: ("Turbo", 85)}
VELOCIDADE_INICIAL = 2
FATOR_GUINADA = 0.6  # guinada usa 60% da velocidade de translação
RAMPA_ACEL = 15  # variação máxima por ciclo (40 ms) ao acelerar
RAMPA_FREIO = 30  # variação máxima por ciclo ao frear

ALTURA_MAX_CM = 300  # None desativa o limite
BATERIA_MIN_DECOLAR = 10
BATERIA_MIN_FLIP = 50
BATERIA_ALERTA = 20
BATERIA_POUSO_AUTO = 10
TEMP_ALERTA = 75
EMERGENCIA_JANELA_S = 1.0

INTERVALO_VIDEO_MS = 15
INTERVALO_UI_MS = 30
INTERVALO_TELEMETRIA_MS = 500

# Kernel de nitidez 3x3 (soma = 1, mantém o brilho)
KERNEL_NITIDEZ = np.array(
    [[0, -0.5, 0], [-0.5, 3.0, -0.5], [0, -0.5, 0]], dtype=np.float32
)

# Cores
COR_FUNDO = "#18181b"
COR_VIDEO_BG = "#09090b"
COR_PAINEL = "#27272a"
COR_BTN = "#3f3f46"
COR_TEXTO = "#f4f4f5"
COR_TEXTO_SEC = "#a1a1aa"
COR_TEXTO_TER = "#71717a"
COR_INFO = "#38bdf8"
COR_OK = "#4ade80"
COR_ALERTA = "#facc15"
COR_ERRO = "#f87171"
COR_PERIGO = "#ef4444"

# Flips: (direção djitellopy, nome, rótulo curto, tecla, linha, coluna)
FLIPS = [
    ("f", "Frente", "Frente", "i", 0, 1),
    ("l", "Esquerda", "Esq", "j", 1, 0),
    ("b", "Trás", "Trás", "k", 1, 1),
    ("r", "Direita", "Dir", "l", 1, 2),
]


class TelloControlApp:

  def __init__(self, root):
    self.root = root
    self.conectado = False
    self.root.title("DJI Tello - Estação de Controle PC")
    self.root.configure(bg=COR_FUNDO)
    self.root.resizable(False, False)
    self.root.protocol("WM_DELETE_WINDOW", self.ao_fechar)

    # Estado compartilhado entre threads
    self._parar = threading.Event()
    self._fechando = False
    self.fila_ui = queue.Queue()
    self._lock_teclas = threading.Lock()
    self.teclas_ativas = set()
    self._release_pendente = {}
    self.telemetria = {"bat": None, "alt": None, "temp": None}
    self.em_manobra = False
    self._lock_manobra = threading.Lock()
    self._erros_log = {}

    # Drone
    self.tello = Tello()
    try:
      self.tello.connect()
      self.tello.streamon()
      try:
        self.tello.set_video_resolution(Tello.RESOLUTION_720P)
        self.tello.set_video_bitrate(Tello.BITRATE_4MBPS)
        self.tello.set_video_fps(Tello.FPS_30)
      except Exception as e:
        log.warning("Não foi possível ajustar o vídeo: %s", e)
      self.frame_read = self.tello.get_frame_read()
    except Exception as e:
      log.exception("Falha na conexão")
      messagebox.showerror(
          "Erro de Conexão",
          f"Não foi possível conectar ao Tello.\nVerifique o Wi-Fi.\n\nDetalhe: {e}",
      )
      self.root.destroy()
      return
    self.conectado = True

    # Estado do app
    self.velocidade = VELOCIDADES[VELOCIDADE_INICIAL][1]
    self.mostrar_mira = True
    self.filtro_nitidez = True
    self.gravando = False
    self._rec_fila = None
    self._rec_thread = None
    self._ultimo_raw = None
    self.frame_nativo = None  # último frame cru (RGB), para fotos
    self._emerg_ts = float("-inf")
    self._contador_solo = 0
    self._pouso_auto_disparado = False
    self._after_video = None
    self._after_tele = None

    os.makedirs(MIDIA_DIR, exist_ok=True)

    self._montar_atalhos()
    self.criar_interface()
    self.vincular_teclado()
    self.mudar_velocidade(VELOCIDADE_INICIAL)

    # Loops
    self._bombear_ui()
    self._thread_rc = threading.Thread(target=self.loop_comandos_rc, daemon=True)
    self._thread_rc.start()
    threading.Thread(target=self.loop_telemetria, daemon=True).start()
    self.atualizar_telemetria()
    self.atualizar_video()

  # --------------------------------------------------------------------------
  # Utilidades
  # --------------------------------------------------------------------------
  def ui(self, fn, *args):
    """Agenda fn(*args) para rodar na thread principal (seguro em qualquer thread)."""
    self.fila_ui.put((fn, args))

  def _bombear_ui(self):
    try:
      while True:
        fn, args = self.fila_ui.get_nowait()
        try:
          fn(*args)
        except tk.TclError:
          pass
        except Exception:
          log.exception("Erro em callback de UI")
    except queue.Empty:
      pass
    try:
      self.root.after(INTERVALO_UI_MS, self._bombear_ui)
    except tk.TclError:
      pass  # janela já destruída

  def _erro_limitado(self, chave, msg):
    """Loga exceção no máximo uma vez a cada 2 s por chave (evita spam)."""
    agora = time.monotonic()
    if agora - self._erros_log.get(chave, 0) > 2.0:
      self._erros_log[chave] = agora
      log.exception(msg)

  def set_status(self, texto, cor=COR_INFO):
    self.ui(self._aplicar_status, texto, cor)

  def _aplicar_status(self, texto, cor):
    self.status_bar.config(text=texto, fg=cor)

  # --------------------------------------------------------------------------
  # Interface
  # --------------------------------------------------------------------------
  def _titulo(self, parent, texto):
    tk.Label(
        parent,
        text=texto,
        bg=COR_FUNDO,
        fg=COR_TEXTO_SEC,
        font=("Segoe UI", 9, "bold"),
    ).pack(anchor="w")

  def _botao(self, parent, texto, comando, bg=COR_PAINEL, fg="white", **kw):
    opcoes = dict(
        text=texto,
        command=comando,
        bg=bg,
        fg=fg,
        activebackground=bg,
        activeforeground=fg,
        relief=tk.FLAT,
        pady=6,
        takefocus=0,  # Espaço/Enter não reaciona o último botão clicado
        cursor="hand2",
    )
    opcoes.update(kw)
    return tk.Button(parent, **opcoes)

  def criar_interface(self):
    main_frame = tk.Frame(self.root, bg=COR_FUNDO)
    main_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

    # --- Esquerda: vídeo ---
    left = tk.Frame(main_frame, bg=COR_VIDEO_BG, bd=2, relief=tk.FLAT)
    left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    self.video_label = tk.Label(left, bg=COR_VIDEO_BG, width=LARGURA, height=ALTURA)
    self.video_label.pack(fill=tk.BOTH, expand=True)
    self.video_label.bind("<Button-1>", lambda e: self.root.focus_set())

    self.status_bar = tk.Label(
        left,
        text="Pronto para decolar. Clique na janela para usar o teclado.",
        bg=COR_PAINEL,
        fg=COR_INFO,
        font=("Segoe UI", 10, "bold"),
        anchor="w",
        padx=10,
        pady=6,
    )
    self.status_bar.pack(fill=tk.X)

    # --- Direita: painel ---
    right = tk.Frame(main_frame, bg=COR_FUNDO, width=290)
    right.pack(side=tk.RIGHT, fill=tk.Y, padx=(12, 0))
    right.pack_propagate(False)

    # Telemetria
    self._titulo(right, "TELEMETRIA")
    tele = tk.Frame(right, bg=COR_PAINEL, padx=10, pady=8)
    tele.pack(fill=tk.X, pady=(4, 12))
    self.lbl_bateria = tk.Label(
        tele, text="Bateria: --%", bg=COR_PAINEL, fg=COR_OK,
        font=("Segoe UI", 11, "bold"),
    )
    self.lbl_bateria.pack(anchor="w")
    self.lbl_altura = tk.Label(
        tele, text="Altura: -- cm", bg=COR_PAINEL, fg=COR_TEXTO,
        font=("Segoe UI", 10),
    )
    self.lbl_altura.pack(anchor="w")
    self.lbl_temp = tk.Label(
        tele, text="Temperatura: -- °C", bg=COR_PAINEL, fg=COR_TEXTO,
        font=("Segoe UI", 10),
    )
    self.lbl_temp.pack(anchor="w")

    # Voo
    self._titulo(right, "VOO")
    voo = tk.Frame(right, bg=COR_FUNDO)
    voo.pack(fill=tk.X, pady=(4, 12))
    self._botao(
        voo, "DECOLAR [T]", self.decolar, bg="#16a34a",
        font=("Segoe UI", 10, "bold"), pady=8,
    ).pack(fill=tk.X, pady=2)
    self._botao(
        voo, "POUSAR [Y]", self.pousar, bg="#2563eb",
        font=("Segoe UI", 10, "bold"), pady=8,
    ).pack(fill=tk.X, pady=2)
    self._botao(
        voo, "EMERGÊNCIA [E ×2]", self.solicitar_emergencia, bg="#dc2626",
        font=("Segoe UI", 10, "bold"),
    ).pack(fill=tk.X, pady=(6, 2))

    # Velocidade
    self._titulo(right, "VELOCIDADE")
    vel = tk.Frame(right, bg=COR_FUNDO)
    vel.pack(fill=tk.X, pady=(4, 12))
    self.btns_vel = {}
    for idx, (nome, _) in VELOCIDADES.items():
      btn = self._botao(
          vel, f"{nome} [{idx}]", lambda i=idx: self.mudar_velocidade(i), pady=5
      )
      pad = (0, 2) if idx == 1 else ((2, 0) if idx == len(VELOCIDADES) else 2)
      btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=pad)
      self.btns_vel[idx] = btn

    # Câmera
    self._titulo(right, "CÂMERA E VISOR")
    cam = tk.Frame(right, bg=COR_FUNDO)
    cam.pack(fill=tk.X, pady=(4, 12))
    self._botao(cam, "Tirar Foto [F]", self.tirar_foto, bg=COR_BTN).pack(
        fill=tk.X, pady=2
    )
    self.btn_rec = self._botao(
        cam, "Gravar Vídeo [R]", self.alternar_gravacao, bg=COR_BTN
    )
    self.btn_rec.pack(fill=tk.X, pady=2)

    sub = tk.Frame(cam, bg=COR_FUNDO)
    sub.pack(fill=tk.X, pady=2)
    self.btn_mira = self._botao(
        sub, "Mira: ON [C]", self.alternar_mira, bg=COR_BTN, fg=COR_OK, pady=5
    )
    self.btn_mira.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2))
    self.btn_nitidez = self._botao(
        sub, "Nitidez: ON [N]", self.alternar_nitidez, bg=COR_BTN, fg=COR_OK, pady=5
    )
    self.btn_nitidez.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))

    # Flips
    self._titulo(right, f"FLIPS (Bateria {BATERIA_MIN_FLIP}%+)")
    grid = tk.Frame(right, bg=COR_FUNDO)
    grid.pack(fill=tk.X, pady=(4, 8))
    for direcao, nome, curto, tecla, linha, coluna in FLIPS:
      self._botao(
          grid,
          f"{curto} [{tecla.upper()}]",
          lambda d=direcao, n=nome: self.fazer_flip(d, n),
      ).grid(row=linha, column=coluna, sticky="ew", padx=2, pady=2)
    grid.columnconfigure((0, 1, 2), weight=1)

    tk.Label(
        right,
        text="Pilotagem: W/A/S/D + Setas",
        bg=COR_FUNDO,
        fg=COR_TEXTO_TER,
        font=("Segoe UI", 9),
    ).pack(side=tk.BOTTOM, pady=4)

  # --------------------------------------------------------------------------
  # Teclado
  # --------------------------------------------------------------------------
  def _montar_atalhos(self):
    self.atalhos = {
        "t": self.decolar,
        "y": self.pousar,
        "e": self.solicitar_emergencia,
        "f": self.tirar_foto,
        "r": self.alternar_gravacao,
        "c": self.alternar_mira,
        "n": self.alternar_nitidez,
        "escape": self.ao_fechar,
    }
    for idx in VELOCIDADES:
      self.atalhos[str(idx)] = lambda i=idx: self.mudar_velocidade(i)
    for direcao, nome, _, tecla, _, _ in FLIPS:
      self.atalhos[tecla] = lambda d=direcao, n=nome: self.fazer_flip(d, n)

  def vincular_teclado(self):
    self.root.bind("<KeyPress>", self.on_key_press)
    self.root.bind("<KeyRelease>", self.on_key_release)
    self.root.bind("<FocusOut>", self.on_focus_out)
    self.root.focus_set()

  def on_key_press(self, event):
    tecla = event.keysym.lower()

    # Auto-repeat no Linux: Release seguido de Press imediato. Cancela o
    # release pendente e trata como repetição.
    pendente = self._release_pendente.pop(tecla, None)
    if pendente is not None:
      self.root.after_cancel(pendente)
      return

    with self._lock_teclas:
      if tecla in self.teclas_ativas:  # auto-repeat no Windows
        return
      self.teclas_ativas.add(tecla)

    acao = self.atalhos.get(tecla)
    if acao:
      acao()

  def on_key_release(self, event):
    tecla = event.keysym.lower()
    if tecla in self._release_pendente:
      return
    self._release_pendente[tecla] = self.root.after(
        15, self._confirmar_release, tecla
    )

  def _confirmar_release(self, tecla):
    self._release_pendente.pop(tecla, None)
    with self._lock_teclas:
      self.teclas_ativas.discard(tecla)

  def on_focus_out(self, _event):
    # Ao perder o foco o KeyRelease nunca chega: zera tudo.
    for after_id in self._release_pendente.values():
      try:
        self.root.after_cancel(after_id)
      except Exception:
        pass
    self._release_pendente.clear()
    with self._lock_teclas:
      self.teclas_ativas.clear()

  def _snapshot_teclas(self):
    with self._lock_teclas:
      return set(self.teclas_ativas)

  # --------------------------------------------------------------------------
  # Comandos de voo
  # --------------------------------------------------------------------------
  def mudar_velocidade(self, idx):
    nome, valor = VELOCIDADES[idx]
    self.velocidade = valor
    self.set_status(f"Velocidade alterada: {nome} ({valor} cm/s)")
    for i, btn in self.btns_vel.items():
      if i == idx:
        btn.config(bg="#eab308", fg="black", font=("Segoe UI", 9, "bold"))
      else:
        btn.config(bg=COR_PAINEL, fg="white", font=("Segoe UI", 9))

  def _manobra(self, fn, msg_inicio, msg_ok, msg_erro, cor_inicio=COR_INFO):
    """Executa um comando bloqueante (takeoff/land/flip) em thread, pausando o RC."""
    with self._lock_manobra:
      if self.em_manobra:
        self.set_status("Aguarde a manobra atual terminar.", COR_ALERTA)
        return
      self.em_manobra = True
    self.set_status(msg_inicio, cor_inicio)

    def _task():
      try:
        self.tello.send_rc_control(0, 0, 0, 0)
        fn()
        self.set_status(msg_ok, COR_OK)
      except Exception as e:
        log.exception(msg_erro)
        self.set_status(f"{msg_erro}: {e}", COR_ERRO)
      finally:
        with self._lock_manobra:
          self.em_manobra = False

    threading.Thread(target=_task, daemon=True).start()

  def decolar(self):
    if self.tello.is_flying:
      return
    bat = self.telemetria["bat"]
    if bat is not None and bat < BATERIA_MIN_DECOLAR:
      self.set_status(
          f"Bateria em {bat}%: decolagem bloqueada (mínimo {BATERIA_MIN_DECOLAR}%).",
          COR_ERRO,
      )
      return
    self._pouso_auto_disparado = False
    self._manobra(
        self.tello.takeoff,
        "Decolando...",
        "Drone no ar!",
        "Takeoff recusado (verifique luz, piso, bateria ou temperatura)",
        COR_ALERTA,
    )

  def pousar(self):
    if not self.tello.is_flying:
      return
    self._manobra(
        self.tello.land,
        "Pousando...",
        "Drone pousado com segurança.",
        "Erro ao pousar",
    )

  def solicitar_emergencia(self):
    """Emergência só dispara com dois acionamentos em até 1 s."""
    agora = time.monotonic()
    if agora - self._emerg_ts <= EMERGENCIA_JANELA_S:
      self._emerg_ts = float("-inf")
      self.emergencia()
    else:
      self._emerg_ts = agora
      self.set_status(
          "EMERGÊNCIA: acione novamente em até 1 s para cortar os motores.",
          COR_ALERTA,
      )

  def emergencia(self):
    def _task():
      try:
        self.tello.emergency()
        # djitellopy não zera is_flying após emergency(); sem isso a thread RC
        # continuaria enviando comandos.
        self.tello.is_flying = False
        self.set_status("EMERGÊNCIA ACIONADA! Motores cortados.", COR_PERIGO)
      except Exception as e:
        log.exception("Erro na emergência")
        self.set_status(f"Erro na emergência: {e}", COR_ERRO)

    threading.Thread(target=_task, daemon=True).start()

  def fazer_flip(self, direcao, nome):
    if not self.tello.is_flying:
      self.set_status("Decole antes de executar flips!", COR_ALERTA)
      return
    bat = self.telemetria["bat"]
    if bat is None:
      self.set_status("Bateria desconhecida: flip bloqueado.", COR_ERRO)
      return
    if bat < BATERIA_MIN_FLIP:
      self.set_status(
          f"Bateria abaixo de {BATERIA_MIN_FLIP}%: flip bloqueado.", COR_ERRO
      )
      return
    self._manobra(
        lambda: self.tello.flip(direcao),
        f"Executando Flip {nome}...",
        f"Flip {nome} concluído!",
        "Flip recusado pelo drone",
    )

  # --------------------------------------------------------------------------
  # Loop de comandos RC (thread)
  # --------------------------------------------------------------------------
  def _calcular_alvo(self):
    teclas = self._snapshot_teclas()
    v = self.velocidade
    vy = int(v * FATOR_GUINADA)

    def eixo(positiva, negativa, valor):
      return valor * (int(positiva in teclas) - int(negativa in teclas))

    lr = eixo("d", "a", v)
    fb = eixo("w", "s", v)
    ud = eixo("up", "down", v)
    yv = eixo("right", "left", vy)

    alt = self.telemetria["alt"]
    if ALTURA_MAX_CM and alt is not None and alt >= ALTURA_MAX_CM and ud > 0:
      ud = 0
    return [lr, fb, ud, yv]

  @staticmethod
  def _passo(atual, alvo):
    acelerando = abs(alvo) > abs(atual) and alvo * atual >= 0
    limite = RAMPA_ACEL if acelerando else RAMPA_FREIO
    delta = max(-limite, min(limite, alvo - atual))
    return atual + delta

  def loop_comandos_rc(self):
    atual = [0, 0, 0, 0]
    while not self._parar.is_set():
      try:
        if self.tello.is_flying and not self.em_manobra:
          alvo = self._calcular_alvo()
          atual = [self._passo(a, t) for a, t in zip(atual, alvo)]
          self.tello.send_rc_control(*atual)
        else:
          atual = [0, 0, 0, 0]
      except Exception:
        self._erro_limitado("rc", "Erro no loop RC")
      self._parar.wait(0.04)

  # --------------------------------------------------------------------------
  # Telemetria
  # --------------------------------------------------------------------------
  def loop_telemetria(self):
    while not self._parar.is_set():
      try:
        self.telemetria = {
            "bat": self.tello.get_battery(),
            "alt": self.tello.get_height(),
            "temp": self.tello.get_temperature(),
        }
      except Exception:
        self._erro_limitado("tele", "Erro ao ler telemetria")
      self._parar.wait(INTERVALO_TELEMETRIA_MS / 1000)

  def atualizar_telemetria(self):
    if self._parar.is_set():
      return
    t = self.telemetria
    bat, alt, temp = t["bat"], t["alt"], t["temp"]

    if bat is not None:
      cor = COR_OK if bat >= 50 else (COR_ALERTA if bat >= BATERIA_ALERTA else COR_PERIGO)
      self.lbl_bateria.config(text=f"Bateria: {bat}%", fg=cor)
    if alt is not None:
      self.lbl_altura.config(text=f"Altura: {alt} cm")
    if temp is not None:
      self.lbl_temp.config(
          text=f"Temperatura: {temp} °C",
          fg=COR_PERIGO if temp >= TEMP_ALERTA else COR_TEXTO,
      )

    # Pouso automático por bateria crítica
    if (
        bat is not None
        and bat <= BATERIA_POUSO_AUTO
        and self.tello.is_flying
        and not self._pouso_auto_disparado
    ):
      self._pouso_auto_disparado = True
      self.set_status(f"Bateria crítica ({bat}%): pouso automático!", COR_PERIGO)
      self.pousar()

    # Reconcilia is_flying se o drone pousou sozinho (bateria, superaquecimento)
    if self.tello.is_flying and not self.em_manobra and alt == 0:
      self._contador_solo += 1
      if self._contador_solo >= 6:  # ~3 s no chão
        self.tello.is_flying = False
        self._contador_solo = 0
        self.set_status("Drone no solo: estado de voo reiniciado.", COR_ALERTA)
    else:
      self._contador_solo = 0

    self._after_tele = self.root.after(
        INTERVALO_TELEMETRIA_MS, self.atualizar_telemetria
    )

  # --------------------------------------------------------------------------
  # Vídeo
  # --------------------------------------------------------------------------
  def atualizar_video(self):
    if self._parar.is_set():
      return
    try:
      self._processar_frame()
    except Exception:
      self._erro_limitado("video", "Erro ao processar vídeo")
    self._after_video = self.root.after(INTERVALO_VIDEO_MS, self.atualizar_video)

  def _processar_frame(self):
    raw = self.frame_read.frame
    if raw is None or raw is self._ultimo_raw:
      return  # sem frame novo: não reprocessa nem regrava
    self._ultimo_raw = raw

    rgb = raw if FRAME_EH_RGB else cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    self.frame_nativo = rgb  # resolução original, sem filtro e sem mira

    frame = cv2.resize(rgb, (LARGURA, ALTURA), interpolation=cv2.INTER_AREA)
    if self.filtro_nitidez:
      frame = cv2.filter2D(frame, -1, KERNEL_NITIDEZ)

    if self.gravando and self._rec_fila is not None:
      try:
        self._rec_fila.put_nowait(frame)
      except queue.Full:
        pass  # descarta frame em vez de travar a UI

    # Overlays desenhados apenas na cópia de exibição
    exibicao = frame.copy()
    if self.mostrar_mira:
      self._desenhar_mira(exibicao)
    if self.gravando:
      cv2.circle(exibicao, (28, 28), 8, (239, 68, 68), -1)
      cv2.putText(
          exibicao, "REC", (44, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
          (239, 68, 68), 2,
      )
    bat = self.telemetria["bat"]
    if bat is not None and bat < BATERIA_ALERTA and int(time.time() * 2) % 2 == 0:
      cv2.rectangle(exibicao, (0, 0), (LARGURA - 1, ALTURA - 1), (239, 68, 68), 8)

    img_tk = ImageTk.PhotoImage(image=Image.fromarray(exibicao))
    self.video_label.img_tk = img_tk  # mantém referência
    self.video_label.config(image=img_tk)

  @staticmethod
  def _desenhar_mira(img):
    cx, cy = LARGURA // 2, ALTURA // 2
    verde = (74, 222, 128)  # frame de exibição está em RGB
    cv2.line(img, (cx - 20, cy), (cx - 6, cy), verde, 2)
    cv2.line(img, (cx + 6, cy), (cx + 20, cy), verde, 2)
    cv2.line(img, (cx, cy - 20), (cx, cy - 6), verde, 2)
    cv2.line(img, (cx, cy + 6), (cx, cy + 20), verde, 2)
    cv2.circle(img, (cx, cy), 2, (239, 68, 68), -1)

  # --------------------------------------------------------------------------
  # Mídia
  # --------------------------------------------------------------------------
  @staticmethod
  def _carimbo():
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")

  def tirar_foto(self):
    frame = self.frame_nativo
    if frame is None:
      self.set_status("Sem imagem disponível para foto.", COR_ALERTA)
      return
    nome = os.path.join(MIDIA_DIR, f"tello_foto_{self._carimbo()}.jpg")
    ok = cv2.imwrite(
        nome, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 95]
    )
    if ok:
      self.set_status(f"Foto salva: {nome}", COR_OK)
    else:
      self.set_status("Falha ao salvar a foto.", COR_ERRO)

  def alternar_gravacao(self):
    if not self.gravando:
      nome = os.path.join(MIDIA_DIR, f"tello_video_{self._carimbo()}.mp4")
      writer = cv2.VideoWriter(
          nome, cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (LARGURA, ALTURA)
      )
      if not writer.isOpened():
        self.set_status("Não foi possível iniciar a gravação.", COR_ERRO)
        return
      self._rec_fila = queue.Queue(maxsize=90)
      self._rec_thread = threading.Thread(
          target=self._loop_gravacao, args=(writer, self._rec_fila), daemon=True
      )
      self._rec_thread.start()
      self.gravando = True
      self.btn_rec.config(text="Parar Gravação [R]", bg="#dc2626")
      self.set_status(f"Gravando vídeo: {nome}", COR_ERRO)
    else:
      self._parar_gravacao()
      self.btn_rec.config(text="Gravar Vídeo [R]", bg=COR_BTN)
      self.set_status("Gravação salva com sucesso!", COR_OK)

  def _loop_gravacao(self, writer, fila):
    while True:
      frame = fila.get()
      if frame is None:
        break
      try:
        writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
      except Exception:
        self._erro_limitado("rec", "Erro ao gravar frame")
    writer.release()

  def _parar_gravacao(self, aguardar=False):
    self.gravando = False
    fila, thread = self._rec_fila, self._rec_thread
    self._rec_fila = None
    self._rec_thread = None
    if fila is not None:
      fila.put(None)  # sentinela: encerra a thread e libera o arquivo
    if aguardar and thread is not None:
      thread.join(timeout=5)

  def alternar_mira(self):
    self.mostrar_mira = not self.mostrar_mira
    self.btn_mira.config(
        text="Mira: ON [C]" if self.mostrar_mira else "Mira: OFF [C]",
        fg=COR_OK if self.mostrar_mira else COR_TEXTO_SEC,
    )

  def alternar_nitidez(self):
    self.filtro_nitidez = not self.filtro_nitidez
    self.btn_nitidez.config(
        text="Nitidez: ON [N]" if self.filtro_nitidez else "Nitidez: OFF [N]",
        fg=COR_OK if self.filtro_nitidez else COR_TEXTO_SEC,
    )

  # --------------------------------------------------------------------------
  # Encerramento
  # --------------------------------------------------------------------------
  def ao_fechar(self):
    if self._fechando:
      return
    self._fechando = True
    self._parar.set()
    for after_id in (self._after_video, self._after_tele):
      if after_id is not None:
        try:
          self.root.after_cancel(after_id)
        except Exception:
          pass
    self._aplicar_status("Encerrando (pousando se necessário)...", COR_ALERTA)
    # O encerramento pode demorar (land bloqueia): faz em thread e mantém a UI viva.
    threading.Thread(target=self._encerrar, daemon=True).start()

  def _encerrar(self):
    try:
      self._parar_gravacao(aguardar=True)
    except Exception:
      log.exception("Erro ao finalizar gravação")

    self._thread_rc.join(timeout=1.0)
    try:
      if self.tello.is_flying:
        self.tello.send_rc_control(0, 0, 0, 0)
      self.tello.end()  # pousa se preciso, streamoff e fecha sockets/threads
    except Exception:
      log.exception("Erro no encerramento do drone")
      try:
        self.tello.streamoff()
      except Exception:
        pass
    self.ui(self.root.destroy)


def main():
  logging.basicConfig(
      level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
  )
  root = tk.Tk()
  app = TelloControlApp(root)
  if app.conectado:
    root.mainloop()


if __name__ == "__main__":
  main()