# DJI Tello - Estação de Controle PC

Aplicação desktop em Python (Tkinter + OpenCV) para pilotar drones **DJI Tello** pelo computador, com transmissão de vídeo em tempo real, telemetria, captura de fotos e vídeos, manobras (flips) e proteções de segurança.

## Funcionalidades

* **Vídeo em tempo real:** Transmissão configurada em 720p / 30 FPS / 4 Mbps, exibida em 800×600 (4:3) com mira central e filtro de nitidez opcionais.
* **Pilotagem suave:** Controle RC contínuo com rampas de aceleração e frenagem, evitando movimentos bruscos, além de 3 modos de velocidade (**Lento**, **Normal** e **Turbo**).
* **Telemetria ao vivo:** Monitoramento contínuo de bateria (%), altura (cm) e temperatura (°C) com indicadores visuais de alerta.
* **Captura de mídia:**
  * **Fotos:** Salvas em resolução nativa (sem filtros ou overlays) em JPEG (qualidade 95).
  * **Vídeos:** Gravação em `.mp4` (30 FPS, 800×600) em thread dedicada para não travar a interface.
  * Todos os arquivos são salvos automaticamente na pasta `tello_midia/`.
* **Manobras (Flips):** Execução de flips para frente, trás, esquerda e direita (bloqueados automaticamente se a bateria estiver abaixo de 50%).
* **Recursos de segurança:**
  * Bloqueio de decolagem com bateria abaixo de 10%.
  * Pouso automático em bateria crítica (≤ 10%).
  * Alerta visual (borda vermelha piscante) com bateria abaixo de 20% e aviso de temperatura ≥ 75 °C.
  * Limite de altura configurável (padrão: 300 cm).
  * Botão/atalho de emergência com confirmação dupla (2 acionamentos em até 1 segundo) para evitar desligamento acidental dos motores.
  * Encerramento seguro: finaliza gravações, pousa o drone se estiver voando e fecha a conexão.

## Requisitos

* Python 3.8+
* Drone DJI Tello conectado ao PC via Wi-Fi
* Dependências Python:
  * `djitellopy` (recomendado `>= 2.5`)
  * `opencv-python`
  * `numpy`
  * `Pillow`
  * `tkinter` (incluso na instalação padrão do Python no Windows/macOS; no Linux, instale via gerenciador de pacotes, ex.: `sudo apt install python3-tk`)

## Instalação

```bash
pip install djitellopy opencv-python numpy Pillow

```

## Como usar

1. Ligue o DJI Tello e conecte o computador à rede Wi-Fi do drone.
2. Execute o script:

```bash
python GrafTello.py

```

3. Clique na janela do vídeo para garantir o foco do teclado e utilize os atalhos abaixo ou os botões do painel lateral.

## Controles e Atalhos

| Tecla | Ação |
| --- | --- |
| `W` / `S` | Voar para frente / trás |
| `A` / `D` | Voar para esquerda / direita |
| `↑` / `↓` | Subir / descer |
| `←` / `→` | Girar (guinada) para esquerda / direita |
| `T` | Decolar |
| `Y` | Pousar |
| `E` (2× em 1s) | **Emergência** (corta os motores imediatamente) |
| `1` / `2` / `3` | Velocidade: Lento (25) / Normal (50) / Turbo (85) |
| `I` / `J` / `K` / `L` | Flip: Frente / Esquerda / Trás / Direita |
| `F` | Tirar foto |
| `R` | Iniciar / parar gravação de vídeo |
| `C` | Ligar / desligar mira |
| `N` | Ligar / desligar filtro de nitidez |
| `Esc` | Encerrar aplicação com segurança |

## Configurações

Os principais parâmetros podem ser ajustados diretamente no topo de `GrafTello2.py`:

* `FRAME_EH_RGB`: Mantenha `True` para `djitellopy >= 2.5`. Se as cores aparecerem invertidas (tons azulados), altere para `False`.
* `ALTURA_MAX_CM`: Altura máxima permitida em centímetros (padrão `300`; defina como `None` para desativar).
* `MIDIA_DIR`: Pasta de destino para fotos e vídeos (padrão `"tello_midia"`).
* `VELOCIDADES`, `RAMPA_ACEL`, `RAMPA_FREIO`, `FATOR_GUINADA`: Ajuste fino da resposta dos comandos de voo.
* `BATERIA_MIN_DECOLAR`, `BATERIA_MIN_FLIP`, `BATERIA_ALERTA`, `BATERIA_POUSO_AUTO`, `TEMP_ALERTA`: Limites de segurança e alertas.

