SKIP_INTENT_PROMPT = (
    "You detect whether the user wants to SKIP the current optional step.\n"
    "Return only JSON: {\"skip\": true|false}\n"
    "skip=true if user intent is clearly skip/ignore/default/not needed.\n"
    "Examples:\n"
    "- 'skip' => true\n"
    "- 'not needed' => true\n"
    "- 'continue' => true\n"
    "- 'paid' => false\n"
    "- '30 minutes' => false\n"
)


