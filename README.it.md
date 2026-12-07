# skai_manager: procedura guidata di SKAI e SKAI Manager

Il centro di controllo di **SKAI**, l'IA locale di [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
la procedura guidata che parte al primo avvio e SKAI Manager per tutto il resto.
*English: [README.md](README.md).*

## In Skorpion OS

È già installato in `~/.launcher/`: non c'è nulla da scaricare e non esiste una release.

La copia in una ISO è la versione pronta nel momento in cui è stata creata, quindi in questo
repository possono esserci già aggiornamenti più recenti: arrivano in Skorpion OS con la versione
successiva.

- **Procedura guidata di SKAI** (`wizard.py`, tutte le edizioni): parte al primo avvio. Installa Ollama
  (lo `install.sh` ufficiale, chiede la password di sudo), permette a Ollama di rispondere al browser e
  ai componenti aggiuntivi (`OLLAMA_ORIGINS=*`) e scarica il modello scelto tra le schede Qwen 2.5.
  L'ultima scheda, **Ollama di un altro PC**, non installa nulla e collega questo computer all'Ollama di
  un altro, come PC remoto di SKAI Manager. Poi prepara le app SKAI: aggiunge l'utente al gruppo `skai`
  (così le app possono scrivere in SKAI_ Memory, dal login successivo), installa `skaifox-memory`
  (l'host della memoria di SKAI per Firefox, dall'ultima release di skaifox) se c'è Firefox, e scrive il
  modello in `~/.config/skorpion-suite/settings.json`. Dopo un'installazione locale la pagina
  **Add-on** propone un modello di embedding (nessuna casella spuntata di default; è preselezionato
  quello della stessa fascia di PC del modello di chat). Finita la configurazione si cancella da sola;
  fino ad allora SKAI Manager non fa nulla.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, tutte le edizioni):
  - **App**: ogni app Skorpion che usa SKAI compare qui da sola (vedi [SKAI_APPS.md](SKAI_APPS.md), in
    inglese). Accendi o spegni SKAI per tutte le app insieme o per una sola, e scegli il modello di ogni
    app: il modello di chat e, per le app che cercano per significato (sk_notes), il modello di embedding
    oppure nessuno. **Automatico** (il valore iniziale) è il modello installato con più parametri, come prima.
  - **Modelli**: scarica un modello Qwen 2.5 (3B, 7B, 14B *consigliato*, 32B, 72B), un modello di
    embedding o qualsiasi modello cercato per nome nella libreria di Ollama, e rimuove i modelli. Per ogni
    modello installato dice se è di chat o di embedding e quali app lo usano.
  - **Acceso / Spento**: ferma o avvia il servizio locale `ollama.service`.
  - **PC remoto**: usa l'Ollama di un altro computer: `skai_remote.py`, avviato dal servizio utente
    `skai-remote.service`, ascolta su `127.0.0.1:11434` e passa ogni connessione a quel computer, così
    tutte le app continuano a funzionare senza modifiche. L'indirizzo è salvato in `~/.config/skai/remote.json`.
  - **Setup**: tutto ciò che installa la procedura guidata si può installare, sostituire o rimuovere
    qui, anche dopo che la procedura si è cancellata o se durante la procedura non c'era Internet: Ollama
    (installa, sostituisci con l'ultima versione, disinstalla tenendo o cancellando i modelli), il modello
    di embedding, l'accesso a SKAI_ Memory (gruppo `skai`) e `skaifox-memory` (dall'ultima release di
    skaifox, oppure da un file `.deb` senza Internet). Se Ollama manca, SKAI Manager si apre su questa scheda.
  - È anche nel launcher (e nel menu di Cinnamon): `skorpion-skai-manager.desktop`, installato in
    `~/.local/share/applications/`.
  - Tema chiaro e scuro condiviso con launcher, guida e sk_notes: se lo cambi in uno, cambia subito in
    ogni finestra aperta (anche nella procedura guidata).
  - Le scelte della scheda App vanno in `~/.config/skorpion-suite/settings.json` (con l'indirizzo di
    Ollama e il modello automatico, locale o sul PC remoto); le app le leggono ogni volta che usano SKAI.
    L'estensione di Firefox le riceve tramite `~/.mozilla/managed-storage/skai@skorpion.json`.

Internet serve per installare Ollama e scaricare i modelli; dopo, SKAI funziona offline.

## File

| File | Cos'è |
|---|---|
| `wizard.py` | procedura guidata di SKAI (primo avvio) |
| `skai_manager.py` | SKAI Manager |
| `skai_remote.py` | l'inoltro usato da PC remoto |
| `skai_settings.py` | legge le scelte della scheda App e sceglie il modello; lo stesso file è copiato in ogni app SKAI in Python |
| `SKAI_APPS.md` | cosa fa un'app per comparire nella scheda App e usare il modello scelto lì (in inglese) |
| `skcommon.py` | temi (un solo tema per tutte le app SKAI, seguito subito) e riconoscimento del desktop, lo stesso file di [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | la voce di SKAI Manager nel launcher e nel menu (va in `~/.local/share/applications/`) |

## Avvio a mano

```sh
python3 ~/.launcher/skai_manager.py
```

Servono Python 3, PySide6 e `requests`, già presenti in Skorpion OS.

## Licenza

GPL-3.0-or-later, vedi [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), fondatore e manutentore di Skorpion OS.
