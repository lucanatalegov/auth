# secrets/

Cartella per le credenziali locali di sviluppo. **Tutto tranne questo README è
escluso da git** (`.gitignore`).

## auth_db_password.txt

Contiene **solo** la password dell'utente PostgreSQL (`AUTH_DB_USER` in `.env`),
nient'altro: niente `chiave=valore`, niente virgolette.

Docker Compose lo monta nel container come `/run/secrets/auth_db_password`;
l'applicazione lo legge tramite `AUTH_DB_PASSWORD_FILE`.

Creazione (PowerShell):

```powershell
Set-Content -Path secrets\auth_db_password.txt -Value 'LA-PASSWORD' -NoNewline -Encoding utf8
```

Creazione (bash):

```bash
printf '%s' 'LA-PASSWORD' > secrets/auth_db_password.txt
chmod 600 secrets/auth_db_password.txt
```

Note:
- L'a capo finale e il BOM (aggiunto da alcuni comandi PowerShell) vengono
  ignorati, quindi anche un file salvato da un editor va bene.
- Su Linux il file deve essere leggibile dall'utente del container
  (`authapi`, UID 1000 di default).
- Se il file manca o è vuoto, l'app non parte e lo dice nel log.

## Produzione (Kubernetes)

La password non sta in un file del repository ma in un Secret:

```bash
kubectl create secret generic auth-api-db --from-file=auth_db_password=./password.txt
```

montato come volume in `/run/secrets` e referenziato con
`AUTH_DB_PASSWORD_FILE=/run/secrets/auth_db_password`.
