# skai_manager: SKAI setup wizard and SKAI Manager

The control centre of **SKAI**, the local AI of [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
the setup wizard that runs at first boot, and SKAI Manager for everything after it.
*Italiano: [README.it.md](README.it.md).*

## In Skorpion OS

Download `skai-manager_<version>_all.deb` from the [latest release](https://github.com/Endrx2008/skai_manager/releases/latest), then:

```sh
sudo apt install ./skai-manager_*_all.deb
```

In a Skorpion OS whose SKAI programs are still files in `~/.launcher/`, then run `skorpion-use-packages` once (without
sudo): the shortcuts stay as they are and open the programs of the packages. The old files are kept in a copy.

- **SKAI setup wizard** (`wizard.py`, every edition): runs at the first login of each user and installs, the first time
  and one choice per page, what SKAI Manager installs, with SKAI Manager's own steps and model lists:
  - **Internet check**: before the first page (and again before installing) a ping to `1.1.1.1`
    (Cloudflare; a connection to its port 443 when ping is filtered). With Internet the wizard goes on
    as below.
  - **No Internet**: a page to connect to a network, with the cable and the Wi-Fi networks (signal,
    saved, open or locked, hidden network, Wi-Fi off). It uses NetworkManager (`nmcli`), so the network
    is saved in the system and connects by itself at the next logins and after a reboot; it asks for
    the sudo password only if NetworkManager wants it. *Refresh* reads the networks again. Connected to a network that has no way out to the Internet (only local, or one that wants a
    login in the browser, as in hotels), the page says which kind it is and offers *Continue on the
    local network* (the AI of another PC on that network, then the setup goes on as usual); the
    notice goes away with *Refresh* and comes back with *Check again*. *Don't install SKAI* removes
    the wizard without installing anything: if you change your mind, SKAI Manager installs everything
    the wizard installs. The wizard never stays for the next login: closing its window (Alt + F4)
    asks the same question, and is refused while the installation runs.
  - **First page** (only with Internet): *Choose and install*; *Use the OS without AI*, which explains that SKAI Manager (in the launcher, in the
    guide, or Alt + F9) can install everything later, then closes the wizard (Cancel or Esc go back).
  - **A look at this computer**: Colibrì is downloaded for this user (about 125 MB, no password) and measures
    the memory, the processor, the graphics card and the disk. Nothing of this leaves the computer.
  - **Text model**: the model the apps talk with. The first card, **AI of another PC**, installs nothing and
    links this computer to another one's AI, like SKAI Manager's Remote PC; then the models Colibrì's scan chose
    for this computer, the *recommended* one selected. Under the cards, always in view, a search finds other
    models on Hugging Face (see *Finding a model* below).
  - **Secondary models**: optional extra models: the embedding models of SKAI Manager (search
    by meaning), with EmbeddingGemma preselected, or none; and the vision
    model with which the gallery [sk_images](https://github.com/Endrx2008/sk_images) finds photos by what they
    show: SigLIP 2 (1.5 GB, with the packages ONNX Runtime and NumPy it runs with), or none.
  - **Summary**, with the disk space check, then one install screen with a progress bar per step:
    Colibrì's service, the models, and the SKAI apps: the user joins the group `skai` (sudo password; the
    apps can write SKAI_ Memory from the next login), `skaifox-memory` (the memory host of SKAI for
    Firefox, from the apt repository of Skorpion OS) when Firefox is there.
  - **Log**: the gear in the header (or Ctrl + L) opens a panel with the live log of everything the
    wizard does: pages and choices, every command with its output, web requests, each install step.
    It is also saved in `~/.local/state/skai/wizard.log`, which stays after the wizard is over.
    Passwords (sudo and Wi-Fi) are never written: not in the panel, not in the file.

  When the setup is over it does not open any more (`~/.config/skorpion-suite/wizard-done`); until then SKAI
  Manager only offers to start it.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, every edition):
  - **Apps**: every Skorpion app that uses SKAI is listed here by itself (see [SKAI_APPS.md](SKAI_APPS.md)).
    Turn SKAI on or off for all apps at once or for one app, and choose the model of each app: the chat
    model and, for the apps that search by meaning (sk_notes), the embedding model or none.
    **Automatic** (the default) is the installed model with the most parameters, as before.
  - **Models**: download one of the models Colibrì chose for this computer (*Scan again* after a change of
    memory or graphics card), an embedding model or a model of Hugging Face, and remove models. Each installed model shows
    whether it is a chat or an embedding model and which apps use it.
    The vision model is here too (SigLIP 2): only the wizard and SKAI Manager download it, never the gallery.
    The vision models of before (Qwen 3.5, Gemma 4, Mirage), if they are there, can be removed with one button.
  - **On / Off**: stops or starts the AI engine (`skai-engine.service`) and, apart from it, the **vision
    model**, which does not depend on the engine and runs only while the gallery has pictures to look at or searches.
  - **Remote PC**: use the AI of another computer: `skai_remote.py`, started by the user service
    `skai-remote.service`, listens on `127.0.0.1:11434` and passes every connection to that computer,
    so every app keeps working unchanged. The address is kept in `~/.config/skai/remote.json`.
    On the other computer a switch in the same tab lets the PCs of the network use its AI (off at first; no
    password and no encryption: only on a network you trust).
  - **Setup**: everything the wizard installs can be installed, replaced or removed here, also after
    the wizard is over or when there was no Internet during it: Colibrì (install, reinstall
    or update, uninstall keeping or deleting the models), the embedding model, the vision model, the SKAI_ Memory
    access (group `skai`) and `skaifox-memory` (from the apt repository of Skorpion OS, on Arch from the latest skaifox release, or from a package
    file without Internet: `.deb` on Debian, `.pkg.tar.zst` on Arch; it uses apt or pacman, whichever
    the system has). When Colibrì is missing SKAI Manager opens on this tab.
  - It is also in the launcher (and in the Cinnamon menu): `skorpion-skai-manager.desktop`, installed in
    `~/.local/share/applications/`.
  - Light and dark theme shared with the launcher, the guide and sk_notes: switched in one of them,
    it changes at once in every open window (also in the wizard).
  - The choices of the Apps tab go to `~/.config/skorpion-suite/settings.json` ; the apps read them each time they use SKAI.
    The Firefox extension gets them through `~/.mozilla/managed-storage/skai@skorpion.json`.
  - **Log**: the gear in the header (or Ctrl + L), in the same place as in the wizard, opens the live
    log of everything SKAI Manager does: actions, every command with its output, web requests,
    downloads, messages and answers. The history of every session stays in
    `~/.local/state/skai/manager.log`, next to the wizard's `wizard.log`. Passwords are never written.
- **Finding a model** (setup wizard and SKAI Manager): a moment after you stop typing, the field lists the
  models of Hugging Face that Colibrì can run: GGUF files, an architecture it knows, no request of access, no
  embedding models; those too big for this computer come last. Choose one and its versions appear under the
  field with their size: ★ marks the one that suits this computer best, those that do not fit can't be clicked.
  SKAI does not check these models: they are published by their authors.

## The AI engine

`skai_engine.py` answers on `localhost:11434` to every SKAI app. It is a service of the user
(`skai-engine.service`), so installing it, turning it on or off and adding models need no password.

- The models that talk run in [Colibrì](https://github.com/JustVugg/colibri), one at a time; the embedding
  models in [llama.cpp](https://github.com/ggml-org/llama.cpp), because Colibrì has none. Both start at the first
  request and free the memory after five minutes without one.
- Programs and models are in `~/.local/share/skai/`. The two programs have a fixed version, and every download is
  checked with its SHA-256.
- The recommended model is the choice of Colibrì, but for one case: when that model would be read from the disk at
  less than one word a second, SKAI recommends the most capable one that stays in the memory.
- It needs a 64 bit Intel or AMD processor with AVX2, FMA and BMI2 (Intel since 2013, AMD since 2015) or a 64 bit ARM
  one. On an older one SKAI can use the AI of another PC.
- Web sites can't use it: only programs, browser extensions and pages of this computer.

The internet is needed to install Colibrì and to download models; after that SKAI works offline.

## Files

| File | What it is |
|---|---|
| `wizard.py` | SKAI setup wizard (first boot) |
| `skai_manager.py` | SKAI Manager |
| `skai_engine.py` | installs the AI engine, finds and downloads the models, and is the service the apps talk to |
| `skai_colibri.py` | what the engine asks Colibrì: the scan of the computer, the versions of a model |
| `skai_remote.py` | the forwarder used by Remote PC |
| `skai_settings.py` | reads the choices of the Apps tab and picks the model; the same file is copied in every Python SKAI app |
| `skai_vision.py` | installs, removes and finds the vision model (SigLIP 2) |
| `SKAI_APPS.md` | what an app does to appear in the Apps tab and use the model chosen there |
| `skcommon.py` | themes (one theme for every SKAI app, followed live) and desktop detection, the same file as in [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | the launcher and menu entry of SKAI Manager |

## Run by hand

```sh
python3 skai_manager.py      # or wizard.py
sh tools/build_deb.sh        # → dist/skai-manager_<version>_all.deb
```

Needs Python 3, PySide6 and `requests`, all part of Skorpion OS.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), founder and maintainer of Skorpion OS.
