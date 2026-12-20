# messager-r1

Relier un **rabbit r1** (via OS3 et le rabbit agent) directement à n'importe quel agent terminal ouvert dans **[herdr](https://herdr.dev)** — à la voix et en photo, loin de l'écran.

Zéro dépendance. Aucun modèle local embarqué : choisissez Claude Code, Grok, Gemini, OpenCode ou un modèle local directement dans `herdr`. Les réponses suivent la langue parlée (français ou anglais).

*English version: [README.md](README.md).*

![Démo split-screen messager-r1](docs/demo.gif)

---

## Installer avec votre agent IA

Collez ce prompt dans Claude Code, Antigravity, OpenCode, Codex ou Grok — [SKILL.md](SKILL.md) le guide pour installer à la fois le **rabbit agent** officiel de Rabbit et **messager-r1** en une seule fois :

```text
Installe et configure https://github.com/jbheren/messager-r1 en suivant son fichier SKILL.md (installation du rabbit agent incluse ; demande-moi d'abord si je veux le démarrage rapide ou un compte standard dédié).
```

---

## Démarrage rapide à la main (3 étapes, sur une seule machine)

### 1. Télécharger le pont
```sh
git clone https://github.com/jbheren/messager-r1.git
cd messager-r1
```

### 2. Le lancer dans un terminal (ou un onglet `herdr`) et choisir son agent
```sh
python3 r1_bridge.py --open
```
`r1_bridge.py` liste les agents ouverts dans `herdr` (ou passez directement `--pane <id_volet>`) et ouvre une mini-interface web locale sur **`http://127.0.0.1:8091/`** (copier les réglages OS3 en 1 clic, changer d'agent `herdr` en direct, envoyer un test rapide, suivre l'activité ; option `--no-ui` pour un mode API seule).

*(Conseil : ouvrez cet agent dans `assistant/` pour qu'il lise [assistant/AGENTS.md](assistant/AGENTS.md) — réponses courtes pour la voix, lecture seule par défaut, confirmation explicite avant de transmettre à un autre agent.)*

### 3. Configurer l'adresse locale dans OS3
Dans les réglages **OS3** → **modèle main** → modèle local personnalisé :
- **URL** : `http://127.0.0.1:8091/v1`
- **Modèle** : `herdr-assistant`
- **Clé API** : vide *(le pont répond seul au test `ping` d'OS3)*

C'est prêt. Appuyez sur le bouton du r1 et parlez à votre agent.

```mermaid
flowchart LR
  r1[rabbit r1<br>voix & photo] --> OS3[OS3<br>cloud rabbit]
  OS3 -- modèle main --> Bridge[r1_bridge.py<br>127.0.0.1:8091]
  Bridge --> Assistant[agent herdr<br>Claude / Grok / Gemini / local]
```

---

## Avertissement sécurité (concernant le `rabbit agent` de Rabbit) & cloisonnement

> **Important — cet avertissement concerne l'application officielle `rabbit agent` de Rabbit, pas `messager-r1` lui-même.**
> `messager-r1` n'écoute que sur `127.0.0.1:8091` et son relais SSH n'accepte qu'une seule action `direct`.
> En revanche, l'application officielle **rabbit agent** de Rabbit peut exécuter des commandes shell avec les droits du compte système dans lequel elle tourne sur ordre d'OS3 (constaté même avec l'option « third-party agents » désactivée).
>
> Le mode « même compte » ci-dessus convient très bien pour un essai rapide ou dans une VM dédiée. Pour un usage quotidien sur votre machine principale, **faites tourner le rabbit agent et le pont sous un compte standard dédié (sans droits admin)** — sur la même machine via `127.0.0.1` ou sur une 2e machine — et reliez-les à `herdr` via le relais SSH verrouillé (`herdr_relay.py`).

### Montage cloisonné : compte dédié ou deux machines (macOS / Linux / Windows)

```mermaid
flowchart LR
  r1[rabbit r1] --> OS3[OS3]
  OS3 --> Bridge[Pont sous compte dédié<br>127.0.0.1:8091]
  Bridge -- commande SSH forcée --> Relay[herdr_relay.py<br>compte / machine herdr]
  Relay --> Assistant[volet assistant herdr]
```

1. **Sur le compte / la machine `herdr`** :
   ```sh
   cp config.example.json config.json
   cp roles.example.json roles.json
   ./role assistant <id_volet> "<nom>"
   ```
2. **Créer un compte standard dédié** (ex. `rabbit-r1`) pour le **rabbit agent**, avec accès lecture seule aux scripts du pont, et générer sa clé SSH :
   - **macOS / Linux** : `./unix/setup_key.sh` (voir [unix/README.md](unix/README.md))
   - **Windows** : `powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\setup-account.ps1`
3. **Verrouiller la clé** dans `~/.ssh/authorized_keys` sur le compte `herdr` :
   ```text
   command="python3 /chemin/vers/messager-r1/herdr_relay.py",from="<ip-pont-ou-127.0.0.1>",restrict ssh-ed25519 AAAA...
   ```
   Pas de shell, pas de tunnel, pas de terminal : la clé ne peut exécuter que `herdr_relay.py` (action `direct` uniquement, vers le rôle `assistant` configuré).
4. **Lancer le pont au démarrage de session** :
   - **macOS / Linux** : `MESSAGER_HOST=user@127.0.0.1 ./unix/install_bridge.sh` *(ou `user@machine-herdr`)*
   - **Windows** : `powershell -NoProfile -ExecutionPolicy Bypass -File C:\messager-r1\install-bridge-task.ps1 -RelayHost user@machine-herdr`

Suivi en direct côté `herdr` : `tail -F journal.log`.

---

## Fichiers

| Fichier | Rôle |
|---|---|
| `SKILL.md` | Skill d'installation lisible par un agent IA (couvre le `rabbit agent` officiel + `messager-r1`, démarrage rapide & SSH cloisonné). |
| `r1_bridge.py` | Pont principal + mini-interface web locale (`http://127.0.0.1:8091/`, Python 3.8+ stdlib seule). Tourne en direct (`python3 r1_bridge.py --open`) ou par SSH (`--host user@machine`). |
| `herdr_relay.py` | Relais + commande forcée SSH côté `herdr` (transmet texte + photos JPEG/PNG ≤ 8 Mo, attend 30 s max, nettoie le TUI, journalise dans `journal.log`). |
| `messenger.py` | Fonctions partagées (config, détection FR/EN, appels `herdr`, résolution des rôles). |
| `assistant/AGENTS.md` | Consignes voix prêtes à l'emploi pour le volet assistant (réglages perso dans `assistant/AGENTS.local.md`, ignoré par git). |
| `role`, `*.example.json` | Utilitaires de config/rôles pour le mode relais SSH. |
| `unix/` | Création de clé & service launchd/systemd pour le mode SSH macOS/Linux. |
| `windows/` | Pont PowerShell natif (`r1-bridge.ps1`) + scripts compte/tâche pour Windows. |

## Limites connues & état

- **Délai voix de 30 s** : le r1 coupe vers 60 s ; le pont rend la main vers 30 s (« j'y travaille, redemande-moi : alors ? ») et la phrase courte suivante récupère la réponse terminée sans relancer l'agent.
- **Réponses texte seul aujourd'hui** : le pont renvoie actuellement du texte brut (plus le `ping` de validation OS3) et n'émet pas encore de `tool_calls`.
- **Pas de push** : OS3 ne permet pas encore de pousser un message spontané vers le r1.
- **État** : pont Windows + relais Linux `herdr` utilisé au quotidien avec un vrai r1 (~11 s voix, ~26 s photo). `r1_bridge.py` testé sous Linux (`--dry-run` + relais local), en attente d'un essai réel avec le rabbit agent macOS.

## Feuille de route

1. **Priorité — Gestion des outils matériels du r1 dans le pont (liste blanche)** : OS3 envoie ~52 outils au modèle `main`, dont **11 outils exécutés directement sur le boîtier r1** (`change_device_settings`, `manage_alarm`, `manage_timer`, `manage_reminder`, `play_music`, `control_music`, `open_device_menu`, `open_photos`, `start_meeting_assistant`, `get_current_location`, `save_note_in_journal`), à côté des outils machine (`shell`, `file_read`, etc.). Prochaine étape : permettre à l'assistant `herdr` de renvoyer un `tool_calls` limité strictement à une liste blanche d'outils r1 sûrs, tout en gardant les outils machine bloqués.
2. **Plugin natif `herdr` (`herdr-plugin.toml`)** : ajouter le manifeste et le topic `herdr-plugin` pour permettre `herdr plugin install jbheren/messager-r1` (démarrage auto, raccourci pour basculer le volet cible, volet de logs en direct).
3. **Veille `r1 rebirth` & `os3-user-api`** : réévaluer les notifications proactives et les évolutions d'OS3 à leur sortie.

## Licence

[MIT](LICENSE)
