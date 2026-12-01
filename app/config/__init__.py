# ============================================================
#  app/config/__init__.py
#  Carica YAML + file versioning + override parametri DB da env
# ============================================================

import os
import re
import yaml


# Variabili d'ambiente che sovrascrivono la sezione postgres: di config.yaml.
# Priorità: variabile d'ambiente (se valorizzata) > config.yaml.
# La password NON ha una variabile diretta: si passa solo tramite file
# (AUTH_DB_PASSWORD_FILE), sia in sviluppo (secret di docker compose) sia in
# produzione (Secret Kubernetes montato come file).
_DB_ENV_VARS = {
    "host":     "AUTH_DB_HOST",
    "port":     "AUTH_DB_PORT",
    "database": "AUTH_DB_NAME",
    "user":     "AUTH_DB_USER",
}
_DB_PASSWORD_FILE_VAR = "AUTH_DB_PASSWORD_FILE"

# config.yaml esterno (es. ConfigMap Kubernetes o bind-mount docker): se
# valorizzata, il file indicato SOSTITUISCE per intero app/config/config.yaml
# copiato nell'immagine al build. Nessun merge: deve essere completo.
_CONFIG_FILE_VAR = "AUTH_CONFIG_FILE"

# Variabili d'ambiente che sovrascrivono i flag booleani di logging:
# (es. in Kubernetes: solo console/stdout, nessun file nel container).
_LOG_ENV_VARS = {
    "file_log_enabled": "AUTH_LOG_FILE_ENABLED",
    "console_enabled":  "AUTH_LOG_CONSOLE_ENABLED",
}
_LOG_LEVEL_VAR = "AUTH_LOG_LEVEL"
_LOG_LEVELS    = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_TRUE_VALUES  = {"true", "1", "yes", "on"}
_FALSE_VALUES = {"false", "0", "no", "off"}

# Segnaposto del template config.yaml.example, es. "<db-password>"
_PLACEHOLDER_RE = re.compile(r"^<[^<>]+>$")


class ConfigError(RuntimeError):
    """Configurazione mancante o non valida: l'app non può partire."""


def _read_file(path: str, fallback: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            content = fh.read().strip()
            return content if content else fallback
    except (OSError, IOError):
        return fallback


def _read_secret_file(path: str, var_name: str) -> str:
    """
    Legge una credenziale da file (es. /run/secrets/auth_db_password).
    - "utf-8-sig" rimuove l'eventuale BOM (PowerShell 5.1 lo aggiunge con
      Out-File/Set-Content -Encoding utf8);
    - rimuove a capo/spazi finali (echo, editor) ma non quelli interni.
    File assente, illeggibile o vuoto → ConfigError (l'app non parte).
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            value = fh.read().rstrip("\r\n \t")
    except OSError as exc:
        raise ConfigError(
            f"{var_name}={path}: impossibile leggere il file della password "
            f"({exc.strerror or exc})"
        ) from None
    if not value:
        raise ConfigError(f"{var_name}={path}: il file della password è vuoto")
    return value


def _parse_bool(value, name: str) -> bool:
    """Booleano da YAML (bool) o da variabile d'ambiente/stringa
    ("true"/"false", "1"/"0", "yes"/"no", "on"/"off"). Altro → ConfigError,
    invece di bool("false") == True."""
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE_VALUES:
        return True
    if text in _FALSE_VALUES:
        return False
    raise ConfigError(f"{name}: valore booleano non valido {value!r} (usare true/false)")


def _apply_log_env(cfg: dict) -> None:
    """Normalizza logging.level (default INFO) e file_log_enabled/
    console_enabled (default true), applicando le variabili AUTH_LOG_* con
    priorità su config.yaml."""
    log_cfg = cfg.setdefault("logging", {}) or {}
    cfg["logging"] = log_cfg

    # Livello: valore non valido → ConfigError (prima ricadeva in silenzio su
    # INFO in setup_logging(), un refuso come "DEBG" passava inosservato).
    env_level = os.environ.get(_LOG_LEVEL_VAR, "").strip()
    name      = _LOG_LEVEL_VAR if env_level else "logging.level"
    level     = (env_level or str(log_cfg.get("level") or "INFO")).strip().upper()
    if level == "WARN":
        level = "WARNING"
    if level not in _LOG_LEVELS:
        raise ConfigError(
            f"{name}: livello di log non valido {level!r} "
            f"(ammessi: {', '.join(_LOG_LEVELS)})"
        )
    log_cfg["level"] = level

    for key, var in _LOG_ENV_VARS.items():
        env_value = os.environ.get(var, "").strip()
        if env_value:
            log_cfg[key] = _parse_bool(env_value, var)
        else:
            log_cfg[key] = _parse_bool(log_cfg.get(key, True), f"logging.{key}")


def _apply_db_env(cfg: dict, root: str) -> None:
    """
    Applica le variabili AUTH_DB_* alla sezione postgres: e registra in
    cfg['postgres']['_sources'] da dove arriva ciascun parametro
    ("env", "file", "config.yaml") — loggato all'avvio da create_app(),
    senza mai includere il valore della password.
    """
    pg = cfg.setdefault("postgres", {}) or {}
    cfg["postgres"] = pg
    sources = {}

    for key, var in _DB_ENV_VARS.items():
        value = os.environ.get(var, "").strip()
        if value:
            pg[key] = value
            sources[key] = f"env {var}"
        else:
            sources[key] = "config.yaml"

    if pg.get("port") is not None:
        try:
            pg["port"] = int(pg["port"])
        except (TypeError, ValueError):
            raise ConfigError(f"Porta PostgreSQL non valida: {pg['port']!r}") from None

    pwd_file = os.environ.get(_DB_PASSWORD_FILE_VAR, "").strip()
    if pwd_file:
        # Path relativo → relativo alla root del progetto (utile con run.py
        # sull'host, es. AUTH_DB_PASSWORD_FILE=secrets/auth_db_password.txt)
        if not os.path.isabs(pwd_file):
            pwd_file = os.path.join(root, pwd_file)
        pg["password"] = _read_secret_file(pwd_file, _DB_PASSWORD_FILE_VAR)
        sources["password"] = f"file {_DB_PASSWORD_FILE_VAR}={pwd_file}"
    else:
        sources["password"] = "config.yaml"

    # Parametri obbligatori: assenti o rimasti al segnaposto del template
    missing = [
        f"{key} (da {sources.get(key, 'config.yaml')})"
        for key in ("host", "database", "user", "password")
        if not str(pg.get(key) or "").strip()
        or _PLACEHOLDER_RE.match(str(pg.get(key)).strip())
    ]
    if missing:
        raise ConfigError(
            "Parametri PostgreSQL mancanti o non configurati: "
            + ", ".join(missing)
            + ". Impostare le variabili AUTH_DB_HOST/AUTH_DB_NAME/AUTH_DB_USER/"
              "AUTH_DB_PASSWORD_FILE oppure la sezione postgres: di config.yaml."
        )

    pg["_sources"] = sources


def load_config(config_path: str = None) -> dict:
    """
    Carica la configurazione completa dell'applicazione.
    File YAML: config_path (se passato) > AUTH_CONFIG_FILE (file esterno,
    sostituisce per intero quello interno) > app/config/config.yaml.
    Priorità release/patch: YAML (se valorizzato) > file ./release, ./patch.
    Priorità parametri DB: variabili AUTH_DB_* > sezione postgres: del YAML.

    cfg['_root'] è la root del progetto, usata da logger.py per
    risolvere logging.dir quando è un path relativo.
    """
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)
    )))

    # Priorità: argomento esplicito > AUTH_CONFIG_FILE > file nell'immagine
    if config_path is not None:
        config_source = "argomento config_path"
    else:
        env_path = os.environ.get(_CONFIG_FILE_VAR, "").strip()
        if env_path:
            # Path relativo → relativo alla root del progetto
            config_path = env_path if os.path.isabs(env_path) else os.path.join(root, env_path)
            config_source = f"env {_CONFIG_FILE_VAR}"
            # Fail-fast: se è stato indicato un file esterno, non ricadere in
            # silenzio su quello interno (girerebbe con la config sbagliata).
            if not os.path.isfile(config_path):
                raise ConfigError(
                    f"{_CONFIG_FILE_VAR}={config_path}: file di configurazione non trovato"
                )
        else:
            config_path = os.path.join(root, "app", "config", "config.yaml")
            config_source = "interno (app/config/config.yaml)"

    try:
        with open(config_path, "r", encoding="utf-8-sig") as fh:
            cfg = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{config_path}: YAML non valido ({exc})") from None
    if not isinstance(cfg, dict):
        raise ConfigError(f"{config_path}: il file non contiene una configurazione YAML valida")
    cfg["_config_file"] = {"path": config_path, "source": config_source}

    cfg.setdefault("version", {})
    cfg["version"]["release"] = (
        cfg["version"].get("release")
        or _read_file(os.path.join(root, "release"), "v1")
    )
    cfg["version"]["patch"] = (
        cfg["version"].get("patch")
        or _read_file(os.path.join(root, "patch"), "1")
    )
    cfg["version"]["build"] = _read_file(os.path.join(root, "version"), "1")

    cfg["_root"] = root
    cfg["soap"]["template_file"] = os.path.join(
        root, cfg["soap"]["template_file"]
    )
    # logging.dir NON viene pre-concatenato qui: la risoluzione
    # (assoluto vs relativo) avviene in app/utils/logger.py
    # tramite _resolve_log_dir(cfg['logging']['dir'], cfg['_root']).

    _apply_log_env(cfg)
    _apply_db_env(cfg, root)

    return cfg
