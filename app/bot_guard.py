SCANNER_USER_AGENT_MARKERS = (
    "acunetix",
    "arachni",
    "dirbuster",
    "feroxbuster",
    "ffuf",
    "gobuster",
    "havij",
    "hydra",
    "joomscan",
    "masscan",
    "metasploit",
    "nessus",
    "nikto",
    "nmap",
    "nuclei",
    "openvas",
    "skipfish",
    "sqlmap",
    "whatweb",
    "wpscan",
    "wfuzz",
    "zgrab",
)


def is_scanner_user_agent(user_agent: str) -> bool:
    lowered = user_agent.lower()
    return any(marker in lowered for marker in SCANNER_USER_AGENT_MARKERS)
