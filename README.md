# skai_manager: SKAI setup wizard and SKAI Manager

The control centre of **SKAI**, the local AI of [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
the setup wizard that runs at first boot, and SKAI Manager for everything after it.
*Italiano: [README.it.md](README.it.md).*

## In Skorpion OS

Already installed in `~/.launcher/`: nothing to download, and there is no release.

The copy in an ISO is the version that was ready when the ISO was built, so this repository may
already have newer updates: they reach Skorpion OS with its next version.

- **SKAI setup wizard** (`wizard.py`, every edition): runs at first boot and installs, the first time
  and one choice per page, what SKAI Manager installs, with SKAI Manager's own steps and model lists:
  - **Internet check**: before the first page (and again before installing) a ping to `1.1.1.1`
    (Cloudflare; a connection to its port 443 when ping is filtered). With Internet the wizard goes on
    as below.
  - **No Internet**: a page to connect to a network, with the cable and the Wi-Fi networks (signal,
    saved, open or locked, hidden network, Wi-Fi off). It uses NetworkManager (`nmcli`), so the network
    is saved in the system and connects by itself at the next logins and after a reboot; it asks for
    the sudo password only if NetworkManager wants it. *Refresh* reads the networks again. Connected to a network that has no way out to the Internet (only local, or one that wants a
    login in the browser, as in hotels), the page says which kind it is and offers *Continue on the
    local network* (the Ollama of another PC on that network, then the setup goes on as usual); the
    notice goes away with *Refresh* and comes back with *Check again*. *Don't install SKAI* removes
    the wizard without installing anything: if you change your mind, SKAI Manager installs everything
    the wizard installs. The wizard never stays for the next login: closing its window (Alt + F4)
    asks the same question, and is refused while the installation runs.
  - **First page** (only with Internet): *Choose and install*; *Use the OS without AI*, which explains that SKAI Manager (in the launcher, in the
    guide, or Alt + F9) can install everything later, then closes the wizard (Cancel or Esc go back).
  - **Text model**: the model the apps talk with. The first card, **Ollama of another PC**, installs
    nothing and links this computer to another one's Ollama, like SKAI Manager's Remote PC; then the
    Qwen 2.5 cards (3B, 7B, 14B *recommended*, 32B), each with its hardware needs (bigger ones, such as
    qwen2.5:72b, by name). Under the cards, always in view, any model of the Ollama library can be chosen by name
    (see *Model names* below).
  - **Secondary models**: optional extra models: the embedding models of SKAI Manager (search
    by meaning), with the one of the same tier as the text model preselected, or none; and the vision
    model that describes the photos for the gallery [sk_images](https://github.com/Endrx2008/sk_images):
    one of the family Qwen 3.5 (2B, 4B, 9B), of Gemma 4 (E2B, E4B, 12B), the tiny Mirage, or none.
  - **Summary**, with the disk space check, then one install screen with a progress bar per step:
    Ollama (official `install.sh`, asks for the sudo password, `OLLAMA_ORIGINS=*` so the browser and
    the add-ons can reach it), the models, and the SKAI apps: the user joins the group `skai` (the
    apps can write SKAI_ Memory from the next login), `skaifox-memory` (the memory host of SKAI for
    Firefox, from the latest skaifox release) when Firefox is there, and the model in
    `~/.config/skorpion-suite/settings.json`.
  - **Log**: the gear in the header (or Ctrl + L) opens a panel with the live log of everything the
    wizard does: pages and choices, every command with its output, web requests, each install step.
    It is also saved in `~/.local/state/skai/wizard.log`, which stays after the wizard is gone.
    Passwords (sudo and Wi-Fi) are never written: not in the panel, not in the file.

  When the setup is over it deletes itself; until then SKAI Manager does nothing.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, every edition):
  - **Apps**: every Skorpion app that uses SKAI is listed here by itself (see [SKAI_APPS.md](SKAI_APPS.md)).
    Turn SKAI on or off for all apps at once or for one app, and choose the model of each app: the chat
    model and, for the apps that search by meaning (sk_notes), the embedding model or none.
    **Automatic** (the default) is the installed model with the most parameters, as before.
  - **Models**: download one of *SKAI's default models* (Qwen 2.5 3B, 7B, 14B *recommended*, 32B), an embedding model
    or any model of the Ollama library by name (see *Model names* below), and remove models. Each installed model shows
    whether it is a chat or an embedding model and which apps use it.
    The vision models are here too, by family (Qwen 3.5, Gemma 4, Mirage); in **Apps** you choose which one an app uses.
  - **On / Off**: stops or starts the local `ollama.service` and, apart from it, the **vision engine**: one
    engine (llama.cpp) for all the Qwen and Gemma vision models, downloaded with the first of them. It does not
    depend on Ollama, opens no network port and runs only while an app has pictures to describe.
  - **Remote PC**: use the Ollama of another computer: `skai_remote.py`, started by the user service
    `skai-remote.service`, listens on `127.0.0.1:11434` and passes every connection to that computer,
    so every app keeps working unchanged. The address is kept in `~/.config/skai/remote.json`.
  - **Setup**: everything the wizard installs can be installed, replaced or removed here, also after
    the wizard deleted itself or when there was no Internet during it: Ollama (install, replace with
    the latest version, uninstall keeping or deleting the models), the embedding model, the vision model, the SKAI_ Memory
    access (group `skai`) and `skaifox-memory` (from the latest skaifox release, or from a package
    file without Internet: `.deb` on Debian, `.pkg.tar.zst` on Arch; it uses apt or pacman, whichever
    the system has). When Ollama is missing SKAI Manager opens on this tab.
  - It is also in the launcher (and in the Cinnamon menu): `skorpion-skai-manager.desktop`, installed in
    `~/.local/share/applications/`.
  - Light and dark theme shared with the launcher, the guide and sk_notes: switched in one of them,
    it changes at once in every open window (also in the wizard).
  - The choices of the Apps tab go to `~/.config/skorpion-suite/settings.json` (with the Ollama address
    and the Automatic model, local or on the remote PC); the apps read them each time they use SKAI.
    The Firefox extension gets them through `~/.mozilla/managed-storage/skai@skorpion.json`.
  - **Log**: the gear in the header (or Ctrl + L), in the same place as in the wizard, opens the live
    log of everything SKAI Manager does: actions, every command with its output, web requests,
    downloads, messages and answers. The history of every session stays in
    `~/.local/state/skai/manager.log`, next to the wizard's `wizard.log`. Passwords are never written.
- **Model names** (setup wizard and SKAI Manager): while you type a model name, a short list of the
  Ollama library models most similar to it opens under the field (the list comes from
  ollama.com/library, downloaded once). Pick one with the arrows or the mouse, then Enter or a click.
  A model with more than one version (e.g. `llama3.2`: 1b, 3b) shows a button per version under the
  field, the size in billions of parameters, as in Skorpion OS 4.0: click the one you want (an exact
  name such as `qwen2.5:7b` works too). Then the wizard goes to the next page, SKAI Manager asks
  whether to download it. Otherwise it says *Model not found* or *No Internet connection* (also
  when the list can't be shown).

The internet is needed to install Ollama and to download models; after that SKAI works offline.

## Files

| File | What it is |
|---|---|
| `wizard.py` | SKAI setup wizard (first boot) |
| `skai_manager.py` | SKAI Manager |
| `skai_remote.py` | the forwarder used by Remote PC |
| `skai_settings.py` | reads the choices of the Apps tab and picks the model; the same file is copied in every Python SKAI app |
| `skai_vision.py` | installs, removes and finds the vision models and their engine; the same file is copied in sk_images |
| `SKAI_APPS.md` | what an app does to appear in the Apps tab and use the model chosen there |
| `skcommon.py` | themes (one theme for every SKAI app, followed live) and desktop detection, the same file as in [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | the launcher and menu entry of SKAI Manager (goes in `~/.local/share/applications/`) |

## Run by hand

```sh
python3 ~/.launcher/skai_manager.py
```

Needs Python 3, PySide6 and `requests`, all part of Skorpion OS.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), founder and maintainer of Skorpion OS.
