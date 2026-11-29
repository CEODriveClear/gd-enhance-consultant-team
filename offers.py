"""Original outreach copy and approved responses for a campaign offer."""

OFFER_FIELDS = {
    "outcome": (160, True),
    "first_step": (180, True),
    "quick_win": (250, True),
    "proof": (240, False),
    "turnaround": (90, False),
    "effort": (120, False),
}

DEMO_OFFER = {
    "outcome": "book more appointments from leads you already have",
    "first_step": "a 15-minute review of your follow-up process",
    "quick_win": "Check how long it takes your last five leads to get a useful first response",
    "proof": "",
    "turnaround": "",
    "effort": "bring one example of a recent inquiry",
}


def sentence(value):
    return value.rstrip(".!?") + "."


def write_sequence(offer, channel):
    outcome = offer["outcome"]
    step = offer["first_step"]
    tip = sentence(offer["quick_win"])
    if channel == "sms":
        return {
            "subject": "",
            "body": f"Hi {{first_name}}, still looking to {outcome}? I can offer {step}. Want the details?",
            "steps": [{"hours": 72, "body": f"One quick thing to try: {tip} Want me to walk you through it?"}],
        }
    details = []
    if offer["proof"]:
        details.append(sentence(offer["proof"]))
    if offer["turnaround"]:
        details.append("Timing: " + sentence(offer["turnaround"]))
    if offer["effort"]:
        details.append("To get started: " + sentence(offer["effort"]))
    body = f"Hi {{first_name}},\n\nStill looking to {outcome}? I can offer {step}."
    if details:
        body += "\n\n" + " ".join(details)
    body += "\n\nWould you like the details?"
    return {
        "subject": "A first step to " + outcome if len(outcome) <= 100 else "A first step toward your goal",
        "body": body,
        "steps": [
            {"hours": 72, "body": f"Hi {{first_name}},\n\nHere’s one thing you can try today: {tip}\n\nWant me to help you apply it?"},
            {"hours": 168, "body": f"Hi {{first_name}},\n\nIf you’re still looking to {outcome}, I can walk you through the next step. Would that help?"},
        ],
    }


def offer_reply(offer, intent, channel):
    if not offer:
        return None
    if intent == "proof":
        return f"{sentence(offer['proof'])} Would you like to see what {offer['first_step']} would cover?" if offer["proof"] else None
    if intent == "quick_win":
        return f"{sentence(offer['quick_win'])} Want help applying it?"
    if intent == "timing":
        return f"Timing for this offer: {sentence(offer['turnaround'])} Would you like to get started?" if offer["turnaround"] else None
    if intent == "effort":
        return f"To get started: {sentence(offer['effort'])} Would you like to see the next step?" if offer["effort"] else None
    if intent == "interested":
        return f"The first step is {sentence(offer['first_step'])} Is your main goal to {offer['outcome']}?"
    if intent == "details":
        if channel == "sms":
            return f"The first step is {sentence(offer['first_step'])} Would you like to book a time?"
        parts = [f"The first step is {sentence(offer['first_step'])}"]
        if offer["turnaround"]:
            parts.append("Timing: " + sentence(offer["turnaround"]))
        if offer["effort"]:
            parts.append("To get started: " + sentence(offer["effort"]))
        parts.append("Would you like to book a time?")
        return "\n\n".join(parts)
    return None
