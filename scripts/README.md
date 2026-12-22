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
| `LOW_RANGE`, `HIGH_RANGE` | Limiti del range: numeri di **esattamente 19 cifre**, al massimo `9223372036854775807` |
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
`PRODUCT_TYPE` e `PRODUCT_CODE`) e lo controlla **per intero** prima di fare qualsiasi cosa.

> 🔒 **Il file è atomico.** Se anche una sola riga non è idonea all'inserimento (un controllo **bloccante** fallisce) l'intero file
> viene rifiutato: exit 2, nessun backup, nessuna scrittura, anche con `--dry-run`. Il piano elenca **tutti** i problemi insieme,
> ognuno con il suo codice (`ADD-E..`), così puoi correggere il file in un colpo solo. Tutti i controlli, con esempi, sono in
> [Controlli di `add`](#controlli-di-add-bloccanti-e-avvisi).

Se il file è valido, per ogni riga:

- `LOW_RANGE` e `HIGH_RANGE` vengono scritti **esattamente come nel file** (devono già avere 19 cifre: non vengono più completati);
- se il BIN è libero ma il **range** della riga (da `LOW_RANGE` a `HIGH_RANGE`) si sovrappone a righe esistenti, la riga
  **viene inserita** e compare l'avviso `ADD-W02` con gli ABI coinvolti. Attenzione: se per uno stesso BIN esistono righe con ABI diversi il
  calculator scarta il risultato (vedi sopra), quindi controlla sempre questi avvisi prima di confermare;
- nella colonna `PRODUCT_CATEGORY` del modulo i PSP possono scrivere `D - Debito`: nella tabella si salva solo il testo prima del
  primo trattino (`D`). I valori ammessi dal modulo sono `P` (Prepagata), `C` (Credito), `D` (Debito), `R` (Revolving);
  qualsiasi altro valore, o la cella vuota, viene salvato com'è ma genera l'avviso `ADD-W01`;
- vengono sempre scritte tutte le colonne; `PRODUCT_TYPE` e `PRODUCT_CODE` sono `""` se non presenti nel file.

Con `--update`, prima degli inserimenti vengono eliminate **tutte le righe degli ABI presenti nel file**. Se una
cancellazione fallisce, il comando si ferma **prima di inserire qualsiasi riga**. Se tra le righe da eliminare ce ne sono con `BIN`
vuoto compare l'avviso `ADD-W03`. `migrate` non ha l'opzione `--update` e non cancella mai righe. I controlli contro la tabella (`ADD-E12`, `ADD-E13`)
tengono conto delle righe che stanno per essere cancellate.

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

Le regole sono applicate sull'intero file **prima** di scrivere qualsiasi cosa. Ogni controllo ha un **codice** che compare uguale nel piano
e in questa sezione: `ADD-…` per `add`, `MIG-…` per `migrate`, `RST-…` per `restore` (`E` = bloccante, `W` = avviso).
Cercando il codice del messaggio in questa pagina si trova la regola, il motivo e un esempio.

### Controlli di `add`: bloccanti e avvisi

Nel piano ogni messaggio ha il formato `ERROR [ADD-E08] row 3: ...` oppure `WARNING [ADD-W01] row 5: ...`: il codice
è lo stesso delle tabelle qui sotto, e `row` è la riga di Excel (intestazione = riga 1).

#### 🛑 Controlli bloccanti

**Se uno solo fallisce, l'intero file viene rifiutato** (exit 2, nessun backup, nessuna scrittura, anche con `--dry-run`).
Le righe completamente vuote sono ignorate; una riga con `BIN` vuoto ma con altri dati blocca il file (`ADD-E14`).

| Codice | Controllo | Esempio non valido |
|---|---|---|
| `ADD-E01` | Il file non è leggibile o non è un Excel valido | file danneggiato, estensione sbagliata |
| `ADD-E02` | Mancano colonne obbligatorie | file senza `ABI` |
| `ADD-E03` | Celle **numeriche** (non testo) in `BIN`, `ABI`, `LOW_RANGE`, `HIGH_RANGE` | Excel salva i numeri come decimali e perde cifre (`4023609999999999999` diventa `4023610000000000000`) e zeri iniziali (`07601` diventa `7601`): formattare le colonne come **Testo** e reinserire i valori. Il messaggio elenca le prime 10 righe coinvolte |
| `ADD-E04` | `BIN` non composto da sole cifre | `40236x` |
| `ADD-E05` | `BIN` più lungo di **8 cifre** | `402360123` |
| `ADD-E06` | `ABI` vuoto | riga senza ABI |
| `ADD-E07` | `LOW_RANGE`/`HIGH_RANGE` vuoti o non composti da sole cifre | `402360.0`, `4.0236e+18` |
| `ADD-E08` | `LOW_RANGE`/`HIGH_RANGE` **non lunghi esattamente 19 caratteri** (né più corti né più lunghi: non vengono più completati) | `402360` oppure `40236000000000000000` |
| `ADD-E09` | `LOW_RANGE`/`HIGH_RANGE` maggiori di `9223372036854775807` (il calculator non riuscirebbe a leggere la tabella) | `9300000000000000000` |
| `ADD-E10` | `LOW_RANGE` maggiore di `HIGH_RANGE` | `4023619999999999999` / `4023609999999999999` |
| `ADD-E11` | Il range ha **più cifre significative della lunghezza del BIN**: dopo le prime `len(BIN)` cifre `LOW_RANGE` può avere solo `0` e `HIGH_RANGE` solo `9` (vedi sotto) | BIN `401820` con `LOW_RANGE 4018202080000000000` |
| `ADD-E12` | Il BIN (esteso a 19 cifre con zeri) è **già compreso in un range esistente**: nella tabella oppure in una riga precedente dello stesso file. Il messaggio indica l'ABI proprietario o la riga del file. Se il proprietario ha **lo stesso ABI** della riga (il PSP che si sovrappone a se stesso: tipico di una revisione della sua lista) il messaggio suggerisce `--update`, che sostituisce tutte le righe di quell'ABI | BIN già presente nella tabella; stesso BIN due volte nel file |
| `ADD-E13` | Esiste già una riga con la **stessa chiave** (`PartitionKey` e `RowKey` uguali al BIN) | BIN già in tabella con un range che non lo contiene |
| `ADD-E14` | `BIN` vuoto su una riga che ha `ABI`, `LOW_RANGE` o `HIGH_RANGE` valorizzati (con `--update` quell'ABI verrebbe cancellato senza inserire nulla al suo posto) | riga con `ABI` = `22222` e `BIN` vuoto |

**Come funziona `ADD-E11`.** afm-calculator conosce solo le prime cifre della carta (pari alla lunghezza del BIN) e completa
il resto con zeri; un range più preciso del BIN non potrebbe mai corrispondere. Il controllo guarda cosa c'è **dopo** la posizione
`len(BIN)`: solo padding (`0` nel `LOW_RANGE`, `9` nell'`HIGH_RANGE`). Non si contano le cifre senza zeri/nove finali, altrimenti
verrebbero scartati a torto i BIN che finiscono con `0` o `9`.

| BIN | `LOW_RANGE` | `HIGH_RANGE` | Esito |
|---|---|---|---|
| `402360` | `4023600000000000000` | `4023609999999999999` | ok |
| `370249` | `3702490000000000000` | `3702499999999999999` | ok (lo `0` e il `9` finali sono del BIN) |
| `370000` | `3700000000000000000` | `3702459999999999999` | ok (un range più largo del BIN va bene) |
| `401820` | `4018202080000000000` | `4018202089999999999` | **`ADD-E11`** (dopo le prime 6 cifre c'è `208`, non padding) |

#### ⚠️ Avvisi (non bloccano mai)

| Codice | Avviso | Perché |
|---|---|---|
| `ADD-W01` | `PRODUCT_CATEGORY` (dopo il taglio al trattino) diverso da `P`, `C`, `D`, `R`, oppure vuoto | il valore viene salvato così com'è (vuoto = `""`), ma nella tabella di produzione la categoria è quasi sempre una di queste lettere. Esempio: `DEBIT` finirebbe in tabella come `DEBIT` e non come `D` |
| `ADD-W02` | Il BIN è libero ma il range della nuova riga si sovrappone a righe esistenti di altri ABI | la riga **viene inserita**; l'avviso riporta gli ABI coinvolti. Se per uno stesso BIN esistono ABI diversi il calculator scarta il risultato: verificare prima di confermare |
| `ADD-W03` | `--update` sta per cancellare righe della tabella con `BIN` (`PartitionKey`) vuoto | l'avviso riporta quante sono e le prime 5 `RowKey`; un file non può ricrearle, quindi controllare prima di confermare (restano nel backup) |

#### Esempio di piano con errori

```text
=== Plan: add BINs ===

Rows to insert: 0

Blocking errors: 4 (the whole file is rejected, nothing is written)
  ERROR [ADD-E12] row 2: BIN 402360 (padded 4023600000000000000) is already inside an existing range (existing ABI 36081)
  ERROR [ADD-E08] row 3: LOW_RANGE '402361' has 6 characters: it must have exactly 19
  ERROR [ADD-E11] row 4: LOW_RANGE 4018202080000000000 is more precise than BIN 401820: after its first 6 digit(s) only '0' is allowed (padding)
  ERROR [ADD-E11] row 4: HIGH_RANGE 4018202089999999999 is more precise than BIN 401820: after its first 6 digit(s) only '9' is allowed (padding)
  Summary: ADD-E08 x1, ADD-E11 x2, ADD-E12 x1

Warnings: 1
  WARNING [ADD-W01] row 5: BIN 402362: PRODUCT_CATEGORY 'DEBIT' is not one of P/C/D/R (stored as given)
  Summary: ADD-W01 x1
```

> Nella tabella di produzione esistono già righe che non rispetterebbero questi controlli (per esempio 1777 righe su 2297 hanno
> range più precisi del BIN, e 3 righe hanno range di 16 caratteri). I controlli valgono solo per i file in ingresso di `add`:
> la tabella esistente non viene toccata e `restore` la riproduce così com'è.

### Controlli di `migrate`

Anche qui ogni messaggio del piano ha il suo codice (`ERROR [MIG-E04] row 3: ...`, `WARNING [MIG-W05] row 2: ...`). Le sezioni del
piano che non sono messaggi (BIN non trovati, ABI diverso, eventi di range) riportano il codice nel titolo, per esempio
`BINs not found [MIG-W01]: 2`; per `MIG-W04` il titolo è `BINs outside their own range or covered by other rows [MIG-W04]: 3`.

#### 🛑 Controlli bloccanti

**Se uno solo fallisce, nessuna riga viene scritta** (exit 2, anche con `--dry-run`). Tutte le righe non valide vengono riportate insieme.

| Codice | Controllo | Esempio non valido |
|---|---|---|
| `MIG-E01` | Il CSV non è leggibile | file inesistente, codifica non valida |
| `MIG-E02` | Mancano colonne obbligatorie (`BIN`, `ABI_FROM`, `ABI_TO`) | CSV senza `ABI_TO` |
| `MIG-E03` | `BIN`, `ABI_FROM` o `ABI_TO` vuoti | `402360;;07601` |
| `MIG-E04` | `BIN` non composto da sole cifre, oppure più lungo di **8 cifre** | `40236x`, `402360123` |

#### ⚠️ Avvisi (non bloccano mai)

| Codice | Avviso | Cosa succede |
|---|---|---|
| `MIG-W01` | Il BIN non è in tabella | non c'è nulla da aggiornare; è elencato in `BINs not found` |
| `MIG-W02` | L'ABI della riga è diverso da `ABI_FROM` (anche solo per lo zero iniziale) | la riga **non viene toccata**; è elencata in `ABI_FROM mismatch` |
| `MIG-W03` | Il BIN è condiviso da più righe (stessa `PartitionKey`) | **ogni** riga con `ABI_FROM` viene aggiornata; l'avviso dice quante |
| `MIG-W04` | **BIN fuori dal proprio range o coperto anche da altre righe**: il BIN (esteso a 19 cifre) non cade nel range della riga che si sta aggiornando (`NOT inside the range of the row being updated`), oppure cade anche nel range di altre righe (`also covered by ...`, con ABI e range). Sezione del piano: `BINs outside their own range or covered by other rows` | solo informativo: `migrate` non modifica mai i range, ma se altre righe con ABI diverso coprono il BIN il calculator scarta il risultato. Il conteggio è per BIN |
| `MIG-W05` | Un range della riga è **più preciso del BIN**: dopo le prime `len(BIN)` cifre `LOW_RANGE` ha cifre diverse da `0` o `HIGH_RANGE` diverse da `9` (stessa regola di `ADD-E11`, ma qui solo avviso) | la riga viene aggiornata comunque |

### Controlli di `restore`

Il restore non applica i controlli di `add`: la tabella di produzione contiene righe che non li rispetterebbero (range di 16 caratteri,
range più precisi del BIN) e il restore deve poterle riportare esattamente com'erano.

#### 🛑 Controlli bloccanti

**Se uno solo fallisce, la tabella non viene toccata** (nessun backup `pre-restore`, nessuna scrittura).

| Codice | Controllo | Uscita |
|---|---|---|
| `RST-E01` | Non esiste un backup con il nome indicato in `--backup` | exit 1 |
| `RST-E02` | Il backup non corrisponde al `sha256` o al numero di righe salvati alla sua creazione (file modificato o corrotto) | exit 1, prima del piano |
| `RST-E03` | Il backup non è scaricabile o è malformato: codifica non valida, header senza `PartitionKey`/`RowKey`, coppie `PartitionKey`/`RowKey` duplicate | exit 1, prima del piano |
| `RST-E04` | `LOW_RANGE` o `HIGH_RANGE` del backup maggiori di `9223372036854775807` (il calculator non riuscirebbe a leggere la tabella) | exit 2, anche con `--dry-run`, dopo aver mostrato il piano |

#### ⚠️ Avvisi (non bloccano mai)

| Codice | Avviso | Cosa succede |
|---|---|---|
| `RST-W01` | Righe del backup con un range **più preciso del BIN** (il BIN è la `PartitionKey`; stessa regola di `ADD-E11`, ma qui solo avviso; le righe con `PartitionKey` non numerica sono ignorate) | un unico avviso riassuntivo con il conteggio e i primi esempi (nel backup di produzione sono ~1800 righe su 2297) |
| `RST-W02` | Il backup non ha i metadati di integrità (caricato a mano) | il controllo `sha256`/numero di righe viene saltato |

> I **fallimenti in scrittura** (errori di Azure, un aggiornamento che fallisce, la verifica finale del restore che trova righe diverse dal
> backup) sono errori di esecuzione e non hanno un codice: il comando esce con exit 1 e il backup caricato prima delle scritture
> è il punto di ritorno.

## Backup: formato, nomi, etichette

- **Dove**: container `bin-table-backups` dello storage account dell'ambiente.
- **Nome**: `<tabella>/<AAAAMMGGTHHMMSSZ>_<operazione>.csv`, con data e ora in **UTC**.
  Esempio: `pagopapweuafmsaissuerrangetable/20261209T101451Z_add.csv`.
- **Operazione**: `add`, `add-update`, `migrate`, `manual`, `pre-restore`.
- **Formato**: CSV UTF-8 con tutte le colonne come stringhe, righe ordinate per chiave (stesso contenuto = stesso file).
  Una tabella vuota produce un backup valido con la sola intestazione.
- **Metadati** del blob: operazione, **etichetta** (`--label`), nome del file sorgente (`source_file`, automaticamente per `add` e `migrate`),
  numero di righe, sha256 del file, utente, versione dello strumento, tabella di origine, data di creazione.
  Sono consultabili con `backups list` e servono al controllo di integrità del restore.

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

Ogni comando che modifica stampa prima un **piano** (righe da inserire/aggiornare/eliminare, errori bloccanti e avvisi;
i numeri di riga sono quelli di Excel/CSV, intestazione = riga 1) e poi, se confermi, l'esito. Ogni errore e ogni avviso inizia con il codice
del controllo (`ERROR [ADD-E08] ...`, `WARNING [MIG-W05] ...`, `ERROR [RST-E04] ...`), descritto in [Regole di validazione](#regole-di-validazione).
Il piano ha un blocco **Blocking errors** e un blocco **Warnings**, ciascuno chiuso da un riepilogo per codice (`Summary: ADD-E08 x2, ADD-E12 x1`).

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
  8 cifre, `MIG-E01`…`MIG-E04`) le segnala tutte insieme, esce con exit 2 e **non scrive nulla**, nemmeno per le righe valide. Così la tabella non resta mai
  a metà strada, con una parte dei BIN migrata e il resto no (il vecchio script processava le righe valide e saltava le altre);
- `cache-refresh` richiede la subscription key di API Management (`AFM_CALCULATOR_SUBSCRIPTION_KEY`);
- `--env` è obbligatorio, e prima di scrivere viene chiesta conferma (salvo `--yes`);
- `add` scrive sempre tutte le colonne (anche `PRODUCT_TYPE` e `PRODUCT_CODE`, vuote se assenti);
- `add` rifiuta l'**intero file** se anche una sola riga non è idonea: prima le righe con BIN già coperto da un range esistente o con chiave
  già presente venivano saltate con un avviso e il resto inserito. Ora sono errori bloccanti (`ADD-E12`, `ADD-E13`);
- `add` non completa più i range: `LOW_RANGE` e `HIGH_RANGE` devono avere **esattamente 19 caratteri** (`ADD-E08`), il `BIN` al massimo 8 cifre
  (`ADD-E05`) e i range non possono essere più precisi del BIN (`ADD-E11`, che sostituisce l'avviso sulle 6 cifre significative);
- nuovi controlli: celle numeriche, `LOW_RANGE` > `HIGH_RANGE`, valori oltre `Long.MAX_VALUE`;
- i messaggi di log e di report sono in inglese.

## Risoluzione dei problemi

| Sintomo | Causa probabile / cosa fare |
|---|---|
| `Environment variable AZURE_STORAGE_CONNECTION_STRING is not set` | Variabile non impostata **in questa shell** (vedi [Credenziali](#credenziali-e-ambienti)) |
| Exit 1 con "no terminal available for confirmation" | Eseguito senza terminale: aggiungere `--yes` |
| Exit 2 con `Numeric cells found where text is required` | Alcune celle sono numeriche: formattare `BIN`, `ABI`, `LOW_RANGE`, `HIGH_RANGE` come **Testo** e reinserire i valori (l'errore indica riga e colonne) |
| Exit 2 con `is not a plain digit string` (`ADD-E04`/`ADD-E07`) | Il valore contiene caratteri non numerici (`402360.0`, `4.0236e+18`, spazi interni, lettere) |
| Exit 2 con `ADD-E08` (`has N characters: it must have exactly 19`) | `LOW_RANGE`/`HIGH_RANGE` devono avere 19 cifre: completarli nel file (zeri a destra per il `LOW_RANGE`, nove per l'`HIGH_RANGE`) |
| Exit 2 con `ADD-E11` (`is more precise than BIN`) | Dopo le prime cifre pari alla lunghezza del BIN il range ha cifre che non sono padding: il range va riportato alla precisione del BIN (vedi [Controlli di `add`](#controlli-di-add-bloccanti-e-avvisi)) |
| `Backup container 'bin-table-backups' does not exist ...` | Il container dei backup non esiste nello storage account: verificare di usare la connection string dell'ambiente giusto, oppure farlo creare dall'infrastruttura (Terraform). `binmgr` non lo crea mai |
| `Backup failed: ...` | Il backup non è stato caricato e non è stato scritto nulla: verificare credenziali e permessi sul container |
| Exit 2 con `ADD-E12` (`is already inside an existing range`) | Esiste già un range che contiene il BIN (nella tabella o in una riga precedente del file); il messaggio indica l'ABI proprietario o la riga. Se l'ABI proprietario è lo stesso del file, usare `--update` (sostituisce tutte le righe di quell'ABI); se è un altro ABI, correggere il file: `--update` non aiuta |
| Exit 2 con `ADD-E13` (`a row with this key already exists`) | Esiste già una riga con `PartitionKey` e `RowKey` uguali al BIN: togliere il BIN dal file o usare `--update` |
| Exit 2 con `ADD-E14` (`BIN is empty but ... is filled`) | Una riga ha dati ma non il BIN: inserire il BIN oppure svuotare del tutto la riga |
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
| `model.py` | padding, precisione dei range rispetto al BIN, normalizzazione delle righe, `Finding` |
| `checks.py` | catalogo dei codici dei controlli (`ADD-…`, `MIG-…`, `RST-…`), tenuto allineato al README da un test |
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
