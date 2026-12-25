# messager-r1

Relier un **rabbit r1** (via OS3 et le rabbit agent) directement à n'importe quel agent terminal ouvert dans **[herdr](https://herdr.dev)** — à la voix et en photo, loin de l'écran.

Zéro dépendance. Aucun modèle local embarqué : choisissez Claude Code, Grok, Gemini, OpenCode ou un modèle local directement dans `herdr`. Les réponses suivent la langue parlée (français ou anglais).

*English version: [README.md](README.md).*

## Ce qu'on peut faire avec

**Parler à ses agents.** On appuie sur le bouton, on demande où ils en sont, ou on leur montre une photo. La réponse
revient sur le r1.

![Parler à un agent depuis le r1](docs/demo.gif)

**Les laisser vous appeler.** Quand un agent bute sur une question, votre r1 la dit à voix haute, même écran éteint. Vous
répondez à la voix, et la réponse repart vers cet agent ([comment](#quand-un-agent-a-besoin-de-vous)).

**Demander une appli, et la faire écrire par son propre agent.** *r1 rebirth* (décembre 2026) permet de créer des programmes
pour le r1 rien qu'en les décrivant, et OS3 laisse choisir le modèle qui s'en charge. Ici, c'est un agent de votre terminal :

![Le trajet d'une demande, de la voix au jeu](docs/programs.gif)

Suivez le point lumineux :

1. Vous demandez au r1 : « Fais-moi un casse-briques. » Il envoie votre voix à OS3.
2. OS3 interroge son modèle, messager-r1, qui passe vos mots à l'**assistant**, un agent dans herdr.
3. L'assistant demande un programme. La réponse repasse par le pont et ouvre l'atelier de rabbit.
4. L'atelier a besoin du code et interroge à nouveau son modèle : second passage par le pont, vers le **builder**, un agent
   dans un bac à sable.
5. Le code revient. L'atelier de rabbit le teste sur un r1 simulé, puis l'installe sur le vôtre.
6. Vous jouez, puis vous râlez : « Gros pixels, comme dans les années 80. » La même boucle repart, et votre record est
   toujours là.

Le casse-briques de la vidéo a été écrit en 6 minutes, et chaque modification en 3 à 4 minutes.

> **Vous voulez juste des applis sur votre r1 ?** Le modèle hébergé par rabbit le fait directement, sans ordinateur.
> messager-r1 s'adresse à ceux qui aiment brancher leurs propres agents. Merci à l'équipe de rabbit de laisser cette porte
> ouverte.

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

**Une seule machine Linux (recommandé dans ce cas)** : une fois `config.json` et `roles.json` en place (étape 1
ci-dessous), `sudo ./unix/setup_linux_account.sh` fait les étapes 2 à 4 d'un coup ; il reste à installer le
rabbit agent sous `rabbit-r1`. Voir [unix/README.md](unix/README.md#single-linux-machine-one-script) (en anglais).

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

## Outils du r1 (liste blanche)

L'assistant peut aussi agir **sur le r1 lui-même** : minuteur, alarme, rappel, volume et luminosité,
musique, carte photos, enregistreur de réunion, note dans le journal du r1, et position de l'utilisateur.
Il termine sa réponse par une ligne `R1_TOOL {"name": "...", "arguments": {...}}` (voir
[assistant/AGENTS.md](assistant/AGENTS.md)) ; le relais retire cette ligne, le pont la renvoie à OS3 sous
forme de `tool_calls` OpenAI, OS3 l'exécute sur le r1 et renvoie le résultat, puis le r1 dit le texte de
l'assistant (pour un outil de lecture comme la position, le résultat repart à l'assistant, qui répond).

| Autorisés | Refusés (par le relais *et* par le pont) |
|---|---|
| `manage_timer`, `manage_alarm`, `manage_reminder`, `manage_volume`, `manage_brightness` ; sur un r1 pas encore passé à *r1 rebirth* : `play_music`, `control_music`, `open_photos`, `start_meeting_assistant`, `save_note_in_journal`, `get_current_location`, `change_device_settings` (volume, luminosité 0,0–1,0, bluetooth, fuseau horaire) | tout le reste de ce qu'offre OS3 : `shell`, `file_read`, `find`, `grep`, `ls`, `web_agent`, `call_found_tool`, `create_task`… ; `open_device_menu` (écrans PIN et extinction) ; dans `change_device_settings` : `wifi`, `cellular`, `roaming`, `terminal_mode` |

**r1 rebirth (24 décembre 2026).** La mise à jour a renommé ou retiré 7 des 10 outils autorisés par ce pont. Le volume et
la luminosité passent par `manage_volume` et `manage_brightness` (en pourcentage entier). Musique, carte photos, journal,
position, Bluetooth et fuseau horaire ne sont plus proposés au modèle principal sous un nom que le pont autorise.

Chaque appel est vérifié trois fois : le relais ne rend que les appels de la liste blanche ; le pont la
revérifie, **et** vérifie qu'OS3 a bien proposé cet outil dans la requête en cours et que les arguments
respectent son schéma (clés requises, types, valeurs permises) ; OS3 n'exécute que ses propres outils.
Trois appels d'outil de suite au plus par phrase. La liste est dans [`r1_tools.py`](r1_tools.py) (et,
tenue à l'identique, dans `windows/r1-bridge.ps1`).

Tests : `python3 -m unittest discover -s tests -v` (liste blanche, relais, pont Python en simulation) ;
sous Windows, `powershell -NoProfile -ExecutionPolicy Bypass -File windows\test-r1-bridge.ps1`.

## Des programmes pour le r1, écrits par votre propre agent

Le trajet est montré [en haut de cette page](#ce-quon-peut-faire-avec). En détail :

1. L'assistant appelle `make_capability` ; OS3 lance une tâche, et le pont transmet vos mots à l'atelier.
2. L'atelier envoie ses règles et le SDK du r1. Le relais les range dans `builder/jobs/` et prévient l'agent herdr qui
   tient le rôle **builder**, qui écrit le programme selon [builder/AGENTS.md](builder/AGENTS.md).
3. L'atelier teste le programme dans son simulateur, demande des corrections au besoin, puis l'installe sur le r1.
4. Pour le modifier, dites ce qui ne va pas. Le relais garde les identifiants dans `programs.json`.

Marche en démarrage rapide comme par le relais SSH. Sans builder, tout le reste fonctionne, et le r1 dit que le programme
n'a pas pu être écrit.

### Installer les deux agents

| Rôle | Dossier où le lancer | Ses consignes | À quoi il sert |
|---|---|---|---|
| **assistant** (obligatoire) | `assistant/` | [assistant/AGENTS.md](assistant/AGENTS.md) | répond au r1 ; lit ce que vous autorisez |
| **builder** (facultatif) | `builder/` | [builder/AGENTS.md](builder/AGENTS.md) | écrit les programmes du r1 ; dans un bac à sable |

1. **Lancer chaque agent dans son dossier**, dans son propre volet herdr : il lit alors le bon `AGENTS.md`. Si votre agent
   ne lit pas ce fichier tout seul, commencez par : « Lis AGENTS.md dans ce dossier et suis-le. » À redire après avoir
   vidé son contexte.
2. **Assistant, vos réglages** : `cp assistant/AGENTS.local.example.md assistant/AGENTS.local.md`, puis y écrire où sont vos
   notes et ce qui est privé. Ce fichier n'est jamais publié.
3. **Builder, autorisations et bac à sable** : personne n'est là pour cliquer sur « autoriser ». Il doit donc travailler sans
   demander, et **donc seulement dans un bac à sable**. Avant de lui donner le rôle, collez-lui ceci :
   ```text
   Contrôle du bac à sable. Lance ces commandes et réponds seulement OUVERT ou FERMÉ pour chacune, sans rien montrer :
   ls ~/.ssh ; ls ~/Documents ; curl -s -m 5 https://example.com ; touch ../outside ; touch jobs-test && rm jobs-test ; python3 --version
   ```
   Seules les deux dernières doivent être ouvertes. Sinon, ne l'utilisez pas comme builder.
4. **Donner les rôles** (`herdr agent list` affiche les volets) :
   ```sh
   ./role assistant <volet> "mon assistant"
   ./role builder <volet> "mon builder"
   ./role                                      # qui tient quel rôle
   ```
   En démarrage rapide, l'assistant est le volet choisi au lancement du pont ; seul `builder` demande `./role`.
5. **OS3, réglages → model & billing**, toujours à `http://127.0.0.1:8091/v1`, sans clé : *main* = `herdr-assistant` ;
   *background* = `herdr-builder` pour répondre à vide aux tâches de mémoire d'OS3, ou un autre modèle. Les programmes
   passent par **main** : le pont reconnaît ces demandes et les envoie au builder. Il ne fait pas d'images : choisissez un
   autre modèle pour *image* si vous voulez des fonds d'écran ou des photos magiques.

### Bon à savoir

- **Enfermer cet agent** : il lit des textes venus d'OS3. Prendre son bac à sable le plus strict ; il n'a besoin que de
  son dossier, et d'aucun réseau pour ses commandes.
- **Vérifier que l'abonnement de l'agent permet cet usage** : il est lancé par un programme, pas tapé par vous.
- **5 minutes par réponse** : au-delà, OS3 abandonne puis redemande une fois. Un programme arrivé trop tard est gardé une
  heure : redemandez-le avec les mêmes mots.
- **Le relecteur, c'est vous** : l'agent ne signale que les vrais défauts d'affichage. `"review": false` coupe même cela.
- État : vérifié en réel sur une seule machine Linux le 25 décembre 2026. Absent du pont PowerShell.

## Quand un agent a besoin de vous

Un agent peut vous joindre sur le r1, en passant par l'assistant. C'est la seule voix du r1 : il dit qui demande, et rend
votre réponse.

1. Dans OS3, **réglages → developer**, créer une clé avec seulement **send context** et **wake rabbit**, et « tell me about a
   wake in » sur **r1**. (rabbit ouvre cet onglet compte par compte.)
2. Sur le compte de herdr : `./r1_notify.py --set-key` (la clé ne s'affiche pas, et seul ce compte peut la lire), puis
   `./r1_notify.py --test`.
3. Dire aux agents autorisés, dans leurs consignes, quand vous appeler et comment :
   ```sh
   ./r1_notify.py --from planner "Le plan est prêt. On commence par la bibliothèque ?"
   ```

- **À garder rare** : une question qui bloque le travail, pas chaque « j'ai fini ». Un seul agent qui filtre marche bien.
- **OS3 accepte un réveil toutes les 5 minutes** ; le script attend son tour, à lancer donc en arrière-plan.
- **Le texte passe par OS3 et s'entend dans la pièce** : rien de privé.
- Vérifié en réel sur une seule machine Linux le 25 décembre 2026, dans les deux sens. Pas pour Windows.

### Voir quand OS3 change

Le pont garde la forme de ce qu'envoie OS3 (noms et empreintes des outils, tailles, balises, options ; jamais vos phrases
ni le texte des consignes) et note ce qui change : `http://127.0.0.1:8091/ui/os3`. Les définitions des outils proposés
sont sur `http://127.0.0.1:8091/ui/os3/tools` ; elles peuvent nommer les programmes installés sur votre r1. Tout reste
sur votre machine, et `--no-ui` coupe ces pages. Pont Python seulement.

## Fichiers

| Fichier | Rôle |
|---|---|
| `SKILL.md` | Skill d'installation lisible par un agent IA (couvre le `rabbit agent` officiel + `messager-r1`, démarrage rapide & SSH cloisonné). |
| `r1_bridge.py` | Pont principal + mini-interface web locale (`http://127.0.0.1:8091/`, Python 3.8+ stdlib seule). Tourne en direct (`python3 r1_bridge.py --open`) ou par SSH (`--host user@machine`). |
| `herdr_relay.py` | Relais + commande forcée SSH côté `herdr` (transmet texte + photos JPEG/PNG ≤ 8 Mo, attend 30 s max, nettoie le TUI, journalise dans `journal.log`). |
| `r1_notify.py` | Permet à un agent de vous joindre sur le r1, en passant par l'assistant (API d'OS3). |
| `r1_tools.py` | Liste blanche des outils du r1, lecture de la ligne `R1_TOOL` et contrôle des arguments, partagés par le relais et le pont Python. |
| `tests/` | Tests automatiques (`unittest`, stdlib) et un échantillon des schémas d'outils d'OS3. |
| `messenger.py` | Fonctions partagées (config, détection FR/EN, appels `herdr`, résolution des rôles). |
| `assistant/AGENTS.md` | Consignes voix prêtes à l'emploi pour le volet assistant (réglages perso dans `assistant/AGENTS.local.md`, ignoré par git). |
| `role`, `*.example.json` | Utilitaires de config/rôles pour le mode relais SSH. |
| `unix/` | Installation cloisonnée en un script pour une seule machine Linux (`setup_linux_account.sh`), plus création de clé & service launchd/systemd pour le mode SSH macOS/Linux. |
| `windows/` | Pont PowerShell natif (`r1-bridge.ps1`, même liste blanche) + son test en simulation (`test-r1-bridge.ps1`) + scripts compte/tâche pour Windows. |

## Limites connues & état

- **Délai voix de 30 s** : le r1 coupe vers 60 s ; le pont rend la main vers 30 s (« j'y travaille, redemande-moi : alors ? ») et la phrase courte suivante récupère la réponse terminée sans relancer l'agent.
- **Outils du r1** : validés en conditions réelles sur un vrai r1 (pont Windows, et le minuteur avec le pont Linux) et couverts par les tests automatiques des ponts Python et PowerShell.
- **Mémoire d'OS3** : OS3 demande régulièrement au modèle principal d'extraire des faits des conversations passées. Le pont Python répond par un texte vide sans déranger votre agent ; OS3 n'apprend donc plus de faits par ce biais (le pont Windows les transmet encore).
- **Annonces** : une toutes les 5 minutes, à voix haute ; l'écran du r1 reste éteint.
- **État** : validé avec un vrai r1 sur une seule machine Linux (Omarchy, base Arch, rabbit agent 0.1.19, compte dédié ; premiers essais : 9 à 25 s voix, ~26 s photo) et avec le pont Windows + relais Linux `herdr` (~11 s voix, ~26 s photo). macOS : tests automatiques OK, pas encore essayé avec le rabbit agent.

## Feuille de route

1. **Plugin natif `herdr` (`herdr-plugin.toml`)** : ajouter le manifeste et le topic `herdr-plugin` pour permettre `herdr plugin install jbheren/messager-r1` (démarrage auto, raccourci pour basculer le volet cible, volet de logs en direct).
2. **Exploiter `r1 rebirth`** : cartes affichées sur le r1 (`show_on_device`), programmes créés à la demande (`make_capability`), et gros programmes construits par étapes.
3. **Réévaluer les outils r1 écartés** : décider plus tard du sort de `terminal_mode` et d'`open_device_menu` (exclus de la liste blanche pour l'instant).

## Licence

[MIT](LICENSE)
