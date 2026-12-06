"""Option keys, defaults and the French text spoken on the speaker."""

DOMAIN = "hermes_speaker"

URL = "url"
API_KEY = "api_key"

PROMPT = "prompt"
MODEL = "model"
SESSION_KEY = "session_key"
HANDOFF_SECONDS = "handoff_seconds"
HANDOFF_MESSAGE = "handoff_message"
RESET_PHRASES = "reset_phrases"
CANCEL_PHRASES = "cancel_phrases"
IDLE_MINUTES = "idle_minutes"
TIMEOUT_SECONDS = "timeout_seconds"

DEFAULTS = {
    PROMPT: (
        "Tu réponds par une enceinte connectée. Ta réponse est lue à voix "
        "haute: une à trois phrases courtes, en français, sans markdown, "
        "listes, liens ni emoji. Écris les heures en toutes lettres, comme on "
        "les dit: « midi trente », « quinze heures seize », « huit heures "
        "moins le quart », jamais « 12 h 30 » ni « 12:30 ». Termine par une "
        "question seulement si tu as besoin d'une réponse de l'utilisateur."
    ),
    MODEL: "",
    SESSION_KEY: "homeassistant:speaker",
    HANDOFF_SECONDS: 8,
    HANDOFF_MESSAGE: "Je travaille dessus, un instant.",
    RESET_PHRASES: (
        "recommencer, on recommence, nouvelle conversation, repartons à zéro"
    ),
    CANCEL_PHRASES: (
        "annule, annuler, annule ça, laisse tomber, oublie ça, stop, arrête"
    ),
    IDLE_MINUTES: 20,
    TIMEOUT_SECONDS: 600,
}

# Assist drops a voice turn after about 30 seconds.
MAX_HANDOFF_SECONDS = 29

SAY_RESET = "D'accord, on recommence."
SAY_CANCELLED = "D'accord, j'annule."
SAY_NOTHING_TO_CANCEL = "Il n'y a rien à annuler."
SAY_EMPTY = "Hermes n'a rien répondu."
SAY_NOT_UNDERSTOOD = "Désolé, je n'ai pas compris."
SAY_ASK_CANCEL = "Je travaille encore sur ta demande précédente, tu veux que j'annule ?"
SAY_BUSY = "Je travaille encore sur ta demande précédente. Repose ta question quand ce sera fini."
SAY_AUTH = "Hermes a refusé la clé d'API."
SAY_CANCEL_UNCONFIRMED = (
    "J'ai demandé à Hermes de s'arrêter, mais je ne suis pas sûr que ce soit fait."
)
SAY_TOO_LONG = "Hermes met trop de temps à répondre."
SAY_UNREACHABLE = "Désolé, je n'arrive pas à joindre Hermes."
SAY_FAILED = "Désolé, Hermes a rencontré un problème."
# Spoken in turn while a handed-off answer is still running.
SAY_PROGRESS = (
    "Je travaille toujours dessus.",
    "Je cherche encore, un instant.",
    "Ça prend plus de temps que prévu, je continue.",
    "Toujours en cours, merci de patienter.",
    "Je n'ai pas encore fini, encore un moment.",
    "Je suis toujours sur ta demande.",
)
SAY_KEEP_GOING = "D'accord, je continue. Dis annule si tu changes d'avis."
SAY_LATE_ANSWER = "Trop tard pour répondre à ma question. Repose ta demande si tu veux."
