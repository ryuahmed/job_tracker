from src.models import ApplicationStatus

# Used by GmailFetcher to build the `after:<timestamp> (...)` API query
GMAIL_SEARCH_TERMS: list[str] = [
    # English
    "application",
    "applied",
    "interview",
    "candidate",
    "assessment",
    '"coding challenge"',
    '"take-home"',
    '"thank you for applying"',
    '"your application"',
    '"application received"',
    '"moving forward"',
    '"job offer"',
    # German
    "Bewerbung",
    "beworben",
    "Eingangsbestätigung",
    "Vorstellungsgespräch",
    "Kennenlerngespräch",
    "Einladung",
    "Absage",
    "Rückmeldung",
    "Auswahlverfahren",
    "Fallstudie",
    "Vertragsangebot",
]

# Checked top-to-bottom (terminal/later stages take priority over initial application)
STAGE_KEYWORDS: list[tuple[ApplicationStatus, list[str]]] = [
    (
        ApplicationStatus.REJECTED,
        [
            # English
            "unfortunately",
            "not moving forward",
            "other candidates",
            "regret to inform",
            "not been selected",
            "position has been filled",
            "decided not to proceed",
            "will not be advancing",
            # German
            "absage",
            "leider",
            "nicht berücksichtigen",
            "anderweitig entschieden",
            "keine positive rückmeldung",
            "nicht in die engere wahl",
            "besetzung der stelle",
            "nicht weiterverfolgen",
        ],
    ),
    (
        ApplicationStatus.OFFER,
        [
            # English
            "pleased to offer",
            "extend an offer",
            "job offer",
            "offer letter",
            "formal offer",
            # German
            "vertragsangebot",
            "arbeitsvertrag",
            "freuen uns, ihnen ein angebot",
            "zusage",
            "einstellungsangebot",
        ],
    ),
    (
        ApplicationStatus.INTERVIEW,
        [
            # English
            "interview",
            "schedule a call",
            "book a time",
            "calendly.com",
            "meet the team",
            "chat with our",
            "introductory call",
            "technical round",
            # German
            "vorstellungsgespräch",
            "kennenlerngespräch",
            "einladung zum gespräch",
            "persönliches gespräch",
            "videogespräch",
            "terminvorschlag",
            "terminvereinbarung",
            "kennenlernen",
        ],
    ),
    (
        ApplicationStatus.ASSESSMENT,
        [
            # English
            "assessment",
            "coding challenge",
            "take-home",
            "technical test",
            "hackerrank",
            "codility",
            "codesignal",
            "online test",
            "case study",
            # German
            "fallstudie",
            "einstellungstest",
            "programmieraufgabe",
            "online-test",
            "arbeitsprobe",
            "fachaufgabe",
        ],
    ),
]