# 🏦 binmgr — gestione della BIN table (Azure Table Storage)

![Python Version](https://img.shields.io/badge/python-3.9%2B-blue)
![Azure Table Storage](https://img.shields.io/badge/Azure-Table_Storage-0078D4?logo=microsoft-azure)
![Azure Blob Storage](https://img.shields.io/badge/Azure-Blob_Storage_backups-0078D4?logo=microsoft-azure)
![Pandas](https://img.shields.io/badge/pandas-Excel_input-150458?logo=pandas)
![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)

`binmgr` è lo strumento a riga di comando per gestire la tabella dei BIN usata da
**afm-calculator** (`pagopa<d|u|p>weuafmsaissuerrangetable`). Permette di:

- **aggiungere** i BIN di un PSP a partire dal modulo Excel (`add`), anche sostituendo tutti i BIN di un ABI (`--update`);
- **migrare** BIN da un ABI a un altro a partire da un CSV (`migrate`);
- **fare un backup** della tabella quando serve (`backup`) e **consultare** i backup disponibili (`backups list`);
- **ripristinare** l'intera tabella a un backup precedente, come una "time machine" (`restore`);
- **invalidare la cache** di afm-calculator (`cache-refresh`);
- **simulare** qualsiasi modifica prima di farla (`--dry-run`).

> ⚠️ Prima di **qualsiasi** scrittura sulla tabella viene creato e caricato un backup nel blob
> container dello stesso ambiente. Se il caricamento fallisce, **non viene scritto nulla**.

## Indice

1. [Come funziona afm-calculator con la tabella](#come-funziona-afm-calculator-con-la-tabella)
2. [Prerequisiti e installazione](#prerequisiti-e-installazione)
3. [Credenziali e ambienti](#credenziali-e-ambienti)
4. [Ricette rapide](#ricette-rapide)
5. [Riferimento dei comandi](#riferimento-dei-comandi)
6. [Regole di validazione](#regole-di-validazione)
7. [Backup: formato, nomi, etichette](#backup-formato-nomi-etichette)
8. [Come funziona il restore](#come-funziona-il-restore)
9. [Come leggere i report e i codici di uscita](#come-leggere-i-report-e-i-codici-di-uscita)
10. [Uso da pipeline (GitHub Actions)](#uso-da-pipeline-github-actions)
11. [Dai vecchi script a binmgr](#dai-vecchi-script-a-binmgr)
12. [Risoluzione dei problemi](#risoluzione-dei-problemi)
13. [Per chi sviluppa](#per-chi-sviluppa)

## Come `afm-calculator` utilizza la tabella `pagopa<d|u|p>weuafmsaissuerrangetable`

Per ogni richiesta afm-calculator riceve i **primi (al massimo) 6 caratteri** della carta (il "BIN"),
li riempie con zeri a destra fino a **19 caratteri** (`StringUtils.rightPad`, es. `402360` → `4023600000000000000`) e
cerca le righe per cui `LOW_RANGE <= valore <= HIGH_RANGE`. Il confronto è **numerico**: il valore e i due estremi sono
trattati come `long` Java (`Long.parseLong(...)` sul BIN riempito, `Long` nell'entità `IssuerRangeEntity`), non come stringhe
(`CalculatorService.getIssuersByBIN`). L'`ABI` delle righe trovate è il PSP che ha emesso la carta.

Per questo i campi che contano davvero sono `LOW_RANGE`, `HIGH_RANGE` e `ABI`.

Cosa ne consegue per chi modifica la tabella:

- `LOW_RANGE` e `HIGH_RANGE` devono essere numeri che **entrano in un `long`** (al massimo `9223372036854775807`, 19 cifre).
  La tabella viene letta e convertita per intero: un solo valore più grande di un `long` non può essere convertito e il caricamento fallisce.
  `binmgr` blocca questi valori sia sui file in ingresso sia nel piano di `add`.
- Essendo numeri, gli zeri iniziali non contano (`0402360000000000000` è il numero `402360000000000000`) e una riga con un range
  più corto di 19 cifre (come le 3 righe a 16 cifre in produzione) copre un intervallo molto più piccolo di quanto sembri.
- Se per lo stesso BIN si trovano righe con **ABI diversi** (range sovrapposti), il calculator **scarta il risultato** e tratta il
  pagamento come non ONUS. Se gli ABI coincidono usa il primo. Per questo `binmgr` segnala sempre le sovrapposizioni.
- Un BIN non numerico viene ignorato (nessun ABI trovato).

Ogni riga ha queste colonne, **sempre presenti come stringhe** (se non c'è un valore, la stringa vuota `""`,
mai un valore nullo: afm-calculator andrebbe in errore):

| Colonna | Significato |
|---|---|
| `PartitionKey`, `RowKey` | Chiave della riga. `PartitionKey` è di solito il BIN ma **non è univoca**: un BIN può avere più righe. L'identità di una riga è la coppia `PartitionKey` + `RowKey`. |
| `ABI` | PSP emittente |
| `ISSUER_ID` | Identificativo dell'emittente (nelle righe inserite da `add` coincide con l'ABI) |
| `CIRCUIT` | Circuito (VISA, MASTERCARD, …) |
| `LOW_RANGE`, `HIGH_RANGE` | Limiti del range: numeri di 19 cifre, al massimo `9223372036854775807` |
| `PRODUCT_CATEGORY`, `PRODUCT_TYPE`, `PRODUCT_CODE` | Informazioni sul prodotto |

> 🕒 **Cache.** afm-calculator carica la tabella in cache (scade ogni 12 ore). Una modifica diventa
> visibile solo alla scadenza della cache, oppure dopo `binmgr cache-refresh`.

## Prerequisiti e installazione

- Python **3.9 o successivo**
- Accesso (connection string) allo storage account dell'ambiente su cui si lavora

```bash
cd scripts
python3 -m pip install -r requirements.txt
```

Tutti i comandi si lanciano dalla cartella `scripts/` con `python3 -m binmgr <comando>`.
Per vedere l'aiuto di un comando: `python3 -m binmgr <comando> --help`.

## Credenziali e ambienti

`binmgr` usa due segreti, entrambi letti **solo da variabili d'ambiente** della stessa shell da cui si lancia il comando
(non vanno mai scritti nei file o passati come parametro):

| Variabile | A cosa serve | Quando serve |
|---|---|---|
| `AZURE_STORAGE_CONNECTION_STRING` | Connection string dello storage account dell'ambiente (tabella e backup). Esiste **uno storage account per ambiente**, quindi una connection string per ambiente | `add`, `migrate`, `backup`, `backups list`, `restore` |
| `AFM_CALCULATOR_SUBSCRIPTION_KEY` | Subscription key di API Management per invalidare la cache di afm-calculator (la chiave dell'ambiente su cui lavori) | solo `cache-refresh` |

macOS / Linux:

```bash
export AZURE_STORAGE_CONNECTION_STRING='DefaultEndpointsProtocol=...'
export AFM_CALCULATOR_SUBSCRIPTION_KEY='...'      # solo se userai cache-refresh
```

PowerShell:

```powershell
$env:AZURE_STORAGE_CONNECTION_STRING = "DefaultEndpointsProtocol=..."
$env:AFM_CALCULATOR_SUBSCRIPTION_KEY = "..."      # solo se userai cache-refresh
```

L'ambiente si sceglie **sempre in modo esplicito** con `--env` (`DEV`, `UAT`, `PROD`, maiuscole o minuscole):
non esiste un valore predefinito, per evitare di operare per errore sull'ambiente sbagliato.

| `--env` | Tabella |
|---|---|
| `DEV` | `pagopadweuafmsaissuerrangetable` |
| `UAT` | `pagopauweuafmsaissuerrangetable` |
| `PROD` | `pagopapweuafmsaissuerrangetable` |

> ⚠️ La connection string e la subscription key devono essere quelle **dello stesso ambiente** indicato con `--env`. Prima di ogni modifica
> il comando mostra ambiente, tabella e **nome dello storage account**: controllali prima di rispondere `y`.

I backup finiscono nel container `bin-table-backups` dello storage account dell'ambiente. Il container **deve già esistere**: lo crea l'infrastruttura (Terraform), non `binmgr`. Se manca, il comando si ferma con un errore prima di leggere o scrivere qualsiasi cosa.

## Comandi rapidi

### 1. Aggiungere i BIN di un nuovo PSP

```bash
# 1) Simulazione: non scrive nulla e non chiede conferme
python3 -m binmgr add --env uat --excel-file /percorso/modulo.xlsx --dry-run

# 2) Se il report è corretto, esecuzione vera (con etichetta descrittiva per il backup)
python3 -m binmgr add --env uat --excel-file /percorso/modulo.xlsx --label "Aggiunta BIN Unicredit"

# 3) Rendere visibili le modifiche ad afm-calculator
python3 -m binmgr cache-refresh --env uat
```

### 2. Sostituire tutti i BIN di un PSP già presente

Con `--update` vengono **eliminate tutte le righe degli ABI presenti nel file** e poi inserite quelle del file.

```bash
python3 -m binmgr add --env prod --excel-file /percorso/modulo.xlsx --update --dry-run
python3 -m binmgr add --env prod --excel-file /percorso/modulo.xlsx --update --label "Sostituzione BIN Nexi"
```

### 3. Spostare BIN da un ABI a un altro

Il CSV è separato da `;` con le colonne `BIN;ABI_FROM;ABI_TO`:

```csv
BIN;ABI_FROM;ABI_TO
402360;36081;07601
```

```bash
python3 -m binmgr migrate --env prod bin_to_migrate.csv --dry-run
python3 -m binmgr migrate --env prod bin_to_migrate.csv --label "Migrazione PostePay a Poste"
```

### 4. Fare un backup a mano (es. prima di una modifica manuale dal portale)

```bash
python3 -m binmgr backup --env prod --label "Prima del rilascio X"
```

### 5. Tornare indietro: trovare e ripristinare un backup

```bash
# Quali backup esistono nel periodo?
python3 -m binmgr backups list --env prod --from 2026-12-01 --to 2026-12-10

# Vedere cosa cambierebbe (nessuna scrittura)
python3 -m binmgr restore --env prod --backup 20261209T101451Z_add.csv --dry-run

# Restore vero: ricorda che un backup `_add`/`_migrate` è la tabella PRIMA di quell'operazione
# (vedi "Come leggere un backup")
python3 -m binmgr restore --env prod --backup 20261209T101451Z_add.csv --label "Rollback aggiunta BIN"

# Poi invalidare la cache
python3 -m binmgr cache-refresh --env prod
```

## Riferimento dei comandi

Opzioni comuni ai comandi che usano la tabella:

| Opzione | Descrizione |
|---|---|
| `--env {DEV,UAT,PROD}` | **Obbligatoria.** Ambiente di destinazione |
| `--table-name NOME` | Usa una tabella diversa da quella dell'ambiente (casi particolari) |
| `--backup-container NOME` | Container dei backup (default `bin-table-backups`) |
| `--label "testo"` | Descrizione libera salvata con il backup, mostrata da `backups list` |
| `--dry-run` | Valida e mostra il report, **senza scrivere nulla** (nessun backup, nessuna domanda) |
| `--yes` | Salta la domanda di conferma `Proceed? [y/N]` che precede ogni modifica. Serve per l'esecuzione **automatica** (es. una GitHub Action), dove nessuno può rispondere: senza `--yes` e senza un terminale il comando si rifiuta di modificare (exit 1). Da terminale, a mano, è meglio **non** usarlo: la domanda mostra ambiente, tabella e storage account, ed è l'ultima occasione per accorgersi di un errore |

### `add`

`add --env ENV --excel-file FILE [--update] [--label ...] [--dry-run] [--yes]`

Legge l'Excel (colonne `BIN`, `ABI`, `CIRCUIT`, `HIGH_RANGE`, `LOW_RANGE`, `PRODUCT_CATEGORY`; opzionali
`PRODUCT_TYPE` e `PRODUCT_CODE`). Per ogni riga:

- i range vengono completati a 19 caratteri (`LOW_RANGE` con zeri, `HIGH_RANGE` con nove);
- se il BIN (con zeri a destra fino a 19 caratteri) **è già compreso in un range esistente**, la riga viene
  **saltata** (non inserita) e viene indicato l'ABI proprietario;
- se invece il BIN è libero ma il **range** della riga (da `LOW_RANGE` a `HIGH_RANGE`) si sovrappone a righe esistenti, la riga
  **viene inserita** e compare un avviso con gli ABI coinvolti. Attenzione: se per uno stesso BIN esistono righe con ABI diversi il
  calculator scarta il risultato (vedi sopra), quindi controlla sempre questi avvisi prima di confermare;
- nella colonna `PRODUCT_CATEGORY` del modulo i PSP possono scrivere `D - Debito`: nella tabella si salva solo il testo prima del
  primo trattino (`D`). I valori ammessi dal modulo sono `P` (Prepagata), `C` (Credito), `D` (Debito), `R` (Revolving);
  qualsiasi altro valore, o la cella vuota, viene salvato com'è ma genera un avviso;
- vengono sempre scritte tutte le colonne; `PRODUCT_TYPE` e `PRODUCT_CODE` sono `""` se non presenti nel file.

Con `--update`, prima degli inserimenti vengono eliminate **tutte le righe degli ABI presenti nel file**. Se una
cancellazione fallisce, il comando si ferma **prima di inserire qualsiasi riga**. Il controllo di sovrapposizione
tiene conto delle righe che stanno per essere cancellate.

### `migrate`

`migrate --env ENV CSV [--label ...] [--dry-run] [--yes]`

Per ogni riga `BIN;ABI_FROM;ABI_TO` cerca **tutte** le righe con `PartitionKey` uguale al BIN e cambia **solo il campo `ABI`**
(`ISSUER_ID` e il resto restano invariati). Una riga della tabella **non viene aggiornata** e viene riportata se:
il BIN non esiste; l'ABI attuale della riga non coincide con `ABI_FROM` (attenzione agli zeri iniziali: `7601` ≠ `07601`).

Poiché la `PartitionKey` non è univoca, un BIN può avere più righe: in quel caso **vengono aggiornate tutte le righe che hanno
`ABI_FROM`** e il piano lo segnala con un avviso (`BIN ... is shared by N rows: K row(s) ... updated`) e nella sezione
"BINs shared by several rows". Le righe dello stesso BIN con un ABI diverso restano invariate e compaiono tra i mismatch di ABI.
Vengono inoltre segnalati (senza bloccare) i casi in cui il range della riga non contiene il BIN o in cui altre righe lo contengono.

### `backup`

`backup --env ENV [--label ...]` — crea subito un backup (operazione `manual`). Non modifica la tabella, non chiede conferme.

### `backups list`

`backups list --env ENV [--from QUANDO] [--to QUANDO]` — elenca i backup in ordine di tempo con data (UTC e locale),
operazione, etichetta, numero di righe e nome del file. `QUANDO` è una data/ora ISO 8601 (`2026-12-09`,
`2026-12-09T10:30`, `2026-12-09T10:30:00+01:00`); senza fuso orario si intende **UTC**. Un `--to` con sola data
include **tutta quella giornata**.

### `restore`

`restore --env ENV --backup NOME [--label ...] [--dry-run] [--yes]`

Riporta **l'intera tabella** allo stato del backup scelto (vedi [Come funziona il restore](#come-funziona-il-restore)).
`--backup` (obbligatorio) accetta il nome completo del blob o solo la parte `AAAAMMGGTHHMMSSZ_operazione.csv`. Il nome si
sceglie dall'elenco di `backups list`.

> ⚠️ **Come leggere un backup.** Prima di ogni scrittura la CLI fotografa la tabella e solo dopo scrive. Il nome del file
> riporta l'ora della fotografia e l'operazione che sta per partire: i backup `add`, `add-update`, `migrate` e `pre-restore`
> contengono quindi la tabella **com'era prima** di quell'operazione. Esempio:
>
> ```
> 09:00  la tabella è nello stato A
> 10:00  add      -> backup 10:00_add.csv (= stato A) -> scrittura -> tabella nello stato B
> 14:00  migrate  -> backup 14:00_migrate.csv (= stato B) -> scrittura -> tabella nello stato C
> ```
>
> Per tornare allo stato **B** (la tabella dopo l'`add` delle 10:00) si ripristina `14:00_migrate.csv`; ripristinare
> `10:00_add.csv` riporta ad **A**, cioè annulla l'`add`. I backup `manual` fotografano la tabella nel momento in cui li crei.
> Il piano del restore lo ricorda con una nota; prova sempre con `--dry-run`.

### `cache-refresh`

`cache-refresh --env ENV [--url URL] [--yes]` — chiede ad afm-calculator di ricaricare la cache con una `GET` su
`/afm/calculator-service/v1/configuration/cache/refresh` tramite API Management. L'URL dipende dall'ambiente:

| `--env` | URL |
|---|---|
| `DEV` | `https://api.dev.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh` |
| `UAT` | `https://api.uat.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh` |
| `PROD` | `https://api.platform.pagopa.it/afm/calculator-service/v1/configuration/cache/refresh` |

La **subscription key** di API Management è un segreto e va impostata nella variabile d'ambiente
`AFM_CALCULATOR_SUBSCRIPTION_KEY` (quella dell'ambiente su cui lavori, come per la connection string). Il comando la invia
nell'header `Ocp-Apim-Subscription-Key` nel formato `<chiave>;product=afm-calculator` e **non la stampa mai**.
Il comando non richiede le credenziali dello storage. `--url` sostituisce l'URL dell'ambiente (utile per provare un'istanza locale).

```bash
export AFM_CALCULATOR_SUBSCRIPTION_KEY='...'
python3 -m binmgr cache-refresh --env uat
```

## Regole di validazione

Le regole sono applicate sull'intero file **prima** di scrivere qualsiasi cosa.

**Bloccano l'operazione** (codice di uscita 2, nessuna scrittura, anche con `--dry-run`):

| Regola | Esempio non valido |
|---|---|
| Mancano colonne obbligatorie | file senza `ABI` |
| `ABI` vuoto | riga senza ABI |
| Celle **numeriche** nelle colonne `BIN`, `ABI`, `LOW_RANGE`, `HIGH_RANGE` | Excel salva i numeri come decimali e perde cifre (`4023609999999999999` diventa `4023610000000000000`) e zeri iniziali (`07601` diventa `7601`): le colonne vanno formattate come **Testo** e i valori reinseriti |
| `LOW_RANGE`/`HIGH_RANGE`/`BIN` non composti da sole cifre | `402360.0`, `4.0236e+18`, `40236x` |
| `LOW_RANGE`/`HIGH_RANGE` più lunghi di 19 caratteri | `40236000000000000000` |
| `LOW_RANGE`/`HIGH_RANGE` maggiori di `9223372036854775807`, sia in `add` (sul valore del file **dopo** il riempimento a 19 cifre) sia in `restore` (sulle righe del backup) | `9300000000000000000`, oppure un `HIGH_RANGE` `92337` che diventa `9233799999999999999`. Il calculator non riuscirebbe a leggere la tabella: in `add` il file viene rifiutato, in `restore` il backup non viene ripristinato. In entrambi i casi non si scrive nulla |
| `LOW_RANGE` maggiore di `HIGH_RANGE` | `4023619...` / `4023609...` |

**Solo avviso** (non bloccano mai):

| Avviso | Perché |
|---|---|
| Più di **6 cifre significative** nel range | afm-calculator riceve al massimo 6 cifre della carta, quindi un range più fine non può mai corrispondere |
| Il range di una nuova riga si sovrappone a righe esistenti | il BIN della riga è libero, quindi la riga **viene inserita**, ma il suo range tocca altre righe: l'avviso riporta gli ABI coinvolti |
| `PRODUCT_CATEGORY` (dopo il taglio al trattino) diverso da `P`, `C`, `D`, `R`, oppure vuoto (solo `add`) | il valore viene salvato così com'è (vuoto = `""`), ma nella tabella di produzione la categoria è quasi sempre una di queste lettere. Esempio: `DEBIT` nel file di un PSP finirebbe in tabella come `DEBIT` e non come `D` |

Le **cifre significative** si contano sul valore completato a 19 caratteri: per `LOW_RANGE` sono le cifre che restano
togliendo gli zeri finali, per `HIGH_RANGE` togliendo i nove finali. Esempio: `LOW_RANGE 4018202080000000000` ha 9 cifre significative → avviso.

> Nella tabella di produzione esistono già righe con più di 6 cifre significative (e 3 righe con range di 16 caratteri).
> Il controllo vale per i file in ingresso; il restore le riproduce così come sono, segnalandole con un unico avviso riassuntivo.

**Non bloccano ma vengono riportate come "saltate"**: BIN già compreso in un range esistente, chiave già esistente.

## Backup: formato, nomi, etichette

- **Dove**: container `bin-table-backups` dello storage account dell'ambiente.
- **Nome**: `<tabella>/<AAAAMMGGTHHMMSSZ>_<operazione>.csv`, con data e ora in **UTC**.
  Esempio: `pagopapweuafmsaissuerrangetable/20261209T101451Z_add.csv`.
- **Operazione**: `add`, `add-update`, `migrate`, `manual`, `pre-restore`.
- **Formato**: CSV UTF-8 con tutte le colonne come stringhe, righe ordinate per chiave (stesso contenuto = stesso file).
  Una tabella vuota produce un backup valido con la sola intestazione.
- **Metadati** del blob: operazione, **etichetta** (`--label`), numero di righe, sha256 del file, utente, versione dello strumento,
  tabella di origine, data di creazione. Servono a `backups list` e al controllo di integrità del restore.

Suggerimento: dai sempre una `--label` parlante (`"Aggiunta BIN Unicredit"`): è ciò che ti aiuterà a scegliere il backup giusto tra qualche mese.

## Come funziona il restore

Il restore riporta **tutta la tabella** esattamente allo stato del backup scelto (non annulla singole modifiche).

1. **Selezione**: `--backup NOME`, scelto dall'elenco di `backups list --from … --to …`.
2. **Controllo di integrità** (bloccante): vengono ricalcolati sha256 e numero di righe del file e confrontati con quelli salvati
   alla creazione. Se non coincidono (file troncato, corrotto o modificato a mano) il restore si ferma. Se il blob non ha metadati
   (caricato a mano) il controllo è saltato con un avviso. Un backup con coppie `PartitionKey`/`RowKey` duplicate è rifiutato.
3. **Piano**: viene mostrato quante righe verrebbero inserite, sostituite, eliminate o lasciate invariate. Con `--dry-run` finisce qui.
4. **Backup di sicurezza** `pre-restore` dello stato attuale (se fallisce, il restore si ferma): anche un restore sbagliato si può annullare.
5. **Allineamento**: si scrivono (modalità *replace*) le righe da inserire/sostituire, poi si eliminano quelle non presenti nel backup.
   La tabella **non viene mai svuotata** e il risultato finale è identico al backup. Le righe che nella tabella hanno proprietà mancanti vengono
   riscritte con tutte le colonne (il restore le "ripara").
6. **Verifica finale**: la tabella viene riletta e confrontata con il backup; qualsiasi differenza è un errore.
7. Ricordati di lanciare `cache-refresh`.

Se il restore si interrompe a metà, **rilancia lo stesso comando**: l'operazione è idempotente.

## Come leggere i report e i codici di uscita

Ogni comando che modifica stampa prima un **piano** (righe da inserire/aggiornare/eliminare, righe saltate con il motivo, avvisi ed errori;
i numeri di riga sono quelli di Excel/CSV, intestazione = riga 1) e poi, se confermi, l'esito.

| Codice | Significato |
|---|---|
| `0` | Operazione completata (o dry-run / niente da fare) |
| `1` | Errore di esecuzione (Azure, credenziali mancanti, backup non caricato, nessun terminale per la conferma senza `--yes`, …) |
| `2` | Input non valido: **non è stato scritto nulla** |
| `130` | Annullato dall'utente alla richiesta di conferma |

## Uso da pipeline (GitHub Actions)

- Nessuna interazione con `--yes`; senza `--yes` e senza terminale il comando **rifiuta** di modificare.
- Usare i codici di uscita per far fallire il job; `--dry-run` è utilizzabile come controllo preventivo.
- Le credenziali arrivano solo da variabili d'ambiente (secret del repository, uno per ambiente): `AZURE_STORAGE_CONNECTION_STRING`
  e, per `cache-refresh`, `AFM_CALCULATOR_SUBSCRIPTION_KEY`.
- Il codice è organizzato in funzioni che ricevono i client Azure come parametri: il package `binmgr` può essere anche importato
  (`binmgr.add.plan_add`, `binmgr.restore.compute_restore_diff`, …).

```yaml
- run: python3 -m binmgr add --env uat --excel-file bins.xlsx --label "PR ${{ github.event.number }}" --yes
  working-directory: scripts
  env:
    AZURE_STORAGE_CONNECTION_STRING: ${{ secrets.BIN_TABLE_UAT_CONNECTION_STRING }}
- run: python3 -m binmgr cache-refresh --env uat --yes
  working-directory: scripts
  env:
    AFM_CALCULATOR_SUBSCRIPTION_KEY: ${{ secrets.AFM_CALCULATOR_UAT_SUBSCRIPTION_KEY }}
```

## Dai vecchi script a binmgr

| Prima | Ora |
|---|---|
| `python3 add_bin.py --excel-file F --table-name T` | `python3 -m binmgr add --env ENV --excel-file F` |
| `python3 add_bin.py --update ...` | `python3 -m binmgr add --env ENV --excel-file F --update` |
| `python3 migrate_bin.py F.csv --env ENV` (default UAT) | `python3 -m binmgr migrate --env ENV F.csv` (`--env` ora obbligatorio) |
| backup locale `backup_<tabella>_<data>.csv` | backup su blob container, vedi sopra; **nessun file locale** |

Cambiamenti di comportamento da conoscere:

- il backup viene caricato su blob container; se non si riesce a caricarlo non si scrive. Il nome del backup viene stampato prima di
  qualsiasi scrittura, così se un'operazione si interrompe sai quale file usare per tornare indietro;
- `migrate` valida **l'intero CSV prima di scrivere**: se anche una sola riga non è valida (campi mancanti, BIN non numerico o più lungo di
  19 caratteri) le segnala tutte insieme, esce con exit 2 e **non scrive nulla**, nemmeno per le righe valide. Così la tabella non resta mai
  a metà strada, con una parte dei BIN migrata e il resto no (il vecchio script processava le righe valide e saltava le altre);
- `cache-refresh` richiede la subscription key di API Management (`AFM_CALCULATOR_SUBSCRIPTION_KEY`);
- `--env` è obbligatorio, e prima di scrivere viene chiesta conferma (salvo `--yes`);
- `add` scrive sempre tutte le colonne (anche `PRODUCT_TYPE` e `PRODUCT_CODE`, vuote se assenti);
- nuovi controlli: celle numeriche, `LOW_RANGE` > `HIGH_RANGE`, cifre significative (avviso);
- i messaggi di log e di report sono in inglese.

## Risoluzione dei problemi

| Sintomo | Causa probabile / cosa fare |
|---|---|
| `Environment variable AZURE_STORAGE_CONNECTION_STRING is not set` | Variabile non impostata **in questa shell** (vedi [Credenziali](#credenziali-e-ambienti)) |
| Exit 1 con "no terminal available for confirmation" | Eseguito senza terminale: aggiungere `--yes` |
| Exit 2 con `Numeric cells found where text is required` | Alcune celle sono numeriche: formattare `BIN`, `ABI`, `LOW_RANGE`, `HIGH_RANGE` come **Testo** e reinserire i valori (l'errore indica riga e colonne) |
| Exit 2 con `is not a plain digit string` | Il valore contiene caratteri non numerici (`402360.0`, `4.0236e+18`, spazi interni, lettere) |
| `Backup container 'bin-table-backups' does not exist ...` | Il container dei backup non esiste nello storage account: verificare di usare la connection string dell'ambiente giusto, oppure farlo creare dall'infrastruttura (Terraform). `binmgr` non lo crea mai |
| `Backup failed: ...` | Il backup non è stato caricato e non è stato scritto nulla: verificare credenziali e permessi sul container |
| Il BIN risulta "saltato: già compreso in un range" | Esiste già un range che lo contiene; il report indica l'ABI proprietario. Per sostituire un PSP usare `--update` |
| Restore: `sha256 mismatch` / `row count mismatch` | Il file del backup non è quello originale: scegliere un altro backup |
| `Environment variable AFM_CALCULATOR_SUBSCRIPTION_KEY is not set` | `cache-refresh` richiede la subscription key di API Management: impostarla nella shell (vedi [Credenziali](#credenziali-e-ambienti)) |
| `Cache refresh failed: HTTP 401/403` | Subscription key errata, scaduta o di un altro ambiente |
| Dopo la modifica AFM non vede i nuovi BIN | Cache non ancora scaduta: `cache-refresh` |

## Per chi sviluppa

Struttura del package `binmgr/` (ogni modulo ha una responsabilità sola e commenti che spiegano il *perché*):

| Modulo | Contenuto |
|---|---|
| `cli.py` | argparse, sottocomandi, conferma, dry-run, codici di uscita |
| `config.py` | ambienti, nomi tabella, credenziali, codici di uscita |
| `model.py` | padding, cifre significative, normalizzazione delle righe, `Finding` |
| `validation.py` | controlli sintattici sui file in ingresso (funzioni pure) |
| `tableio.py` | lettura snapshot e scritture a batch (max 100 operazioni per `PartitionKey`) |
| `backup.py` | nomi, formato CSV, metadati, creazione/elenco/download dei backup |
| `add.py`, `migrate.py`, `restore.py` | `plan_*` (funzioni pure sullo snapshot) e `apply_*` (backup + scritture) |
| `cache.py` | invalidazione cache |
| `report.py` | report testuali |

Ogni comando che modifica ha due fasi: **plan** (pura, simula tutto in memoria) e **apply** (backup, poi scritture). Il `--dry-run` esegue solo il plan,
quindi simulazione ed esecuzione reale non possono divergere.

Test (non richiedono Azure: usano client finti in memoria):

```bash
cd scripts
python3 -m pip install -r requirements-dev.txt
python3 -m pytest tests -q
```
