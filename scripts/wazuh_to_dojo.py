#!/usr/bin/env python3
import os, json, getpass
import requests, urllib3

# ===================== SETTINGS TO ADAPT =====================
WAZUH_URL = "https://10.200.42.98:9200"
WAZUH_USER = "defectdojo-export"
DD_URL = "https://10.200.42.98:8443"
ORGANIZATION = "Demo-Org"
SEVERITY = "Critical"
WORKSTATION_PREFIX = "MG"
PAGE_SIZE = 10000
MAX_PAGES = 1  # 0 = all pages; 1 = quick test
DRY_RUN = False  # True = export only, nothing is sent to DefectDojo
VERIFY_TLS = False  # False while certificates are self-signed
SELECTION = ["servers"]  # later: ["servers", "workstations"]
CATEGORIES = {
    "servers": {
        "workstation": False,
        "asset": "Wazuh - Servers",
        "engagement": "Wazuh Critical - Servers",
    },
    "workstations": {
        "workstation": True,
        "asset": "Wazuh - Workstations",
        "engagement": "Wazuh Critical - Workstations",
    },
}
# =============================================================

# Passwords: environment variables, otherwise typed at the prompt
WAZUH_PASS = os.environ.get("WAZUH_PASS") or getpass.getpass("Wazuh password: ")
DD_TOKEN = os.environ.get("DD_TOKEN") or getpass.getpass("DefectDojo token: ")

if not VERIFY_TLS:
    urllib3.disable_warnings()


def build_query(is_workstation):
    # Workstations = agent names starting with the prefix; servers = all others
    prefix = {"prefix": {"agent.name": WORKSTATION_PREFIX}}
    q = {"bool": {"filter": [{"term": {"vulnerability.severity": SEVERITY}}]}}
    if is_workstation:
        q["bool"]["filter"].append(prefix)
    else:
        q["bool"]["must_not"] = [prefix]
    return {"size": PAGE_SIZE, "query": q}


def pages(query):
    # Scroll API: a consistent snapshot, read page by page
    auth = (WAZUH_USER, WAZUH_PASS)
    url = f"{WAZUH_URL}/wazuh-states-vulnerabilities-*/_search?scroll=5m"
    r = requests.post(url, json=query, auth=auth, verify=VERIFY_TLS, timeout=300)
    r.raise_for_status()
    data = r.json()
    scroll_id = data.get("_scroll_id")
    try:
        while data["hits"]["hits"]:
            data.pop("_scroll_id", None)
            yield data
            r = requests.post(
                f"{WAZUH_URL}/_search/scroll",
                json={"scroll": "5m", "scroll_id": scroll_id},
                auth=auth,
                verify=VERIFY_TLS,
                timeout=300,
            )
            r.raise_for_status()
            data = r.json()
            scroll_id = data.get("_scroll_id", scroll_id)
    finally:
        # Release the scroll context on the Wazuh indexer
        try:
            requests.delete(
                f"{WAZUH_URL}/_search/scroll",
                json={"scroll_id": [scroll_id]},
                auth=auth,
                verify=VERIFY_TLS,
                timeout=60,
            )
        except Exception:
            pass


def send_to_dojo(data, cat, n):
    # Each page is uploaded to DefectDojo as a separate file
    fields = {
        "scan_type": "Wazuh",
        "product_type_name": ORGANIZATION,  # = Organization in the UI
        "product_name": cat["asset"],  # = Asset in the UI
        "engagement_name": cat["engagement"],
        "test_title": f"Wazuh {SEVERITY}",
        "auto_create_context": "true",
    }
    files = {
        "file": (f"wazuh-page-{n}.json", json.dumps(data).encode(), "application/json")
    }
    r = requests.post(
        f"{DD_URL}/api/v2/reimport-scan/",
        headers={"Authorization": f"Token {DD_TOKEN}"},
        data=fields,
        files=files,
        verify=VERIFY_TLS,
        timeout=1800,
    )
    return r.status_code, r.text[:300]


for name in SELECTION:
    cat = CATEGORIES[name]
    total = 0
    print(f"== {name} ==")
    for n, data in enumerate(pages(build_query(cat["workstation"])), start=1):
        count = len(data["hits"]["hits"])
        total += count
        if DRY_RUN:
            print(f"  page {n}: {count} rows (DRY_RUN, nothing sent)")
        else:
            code, msg = send_to_dojo(data, cat, n)
            print(f"  page {n}: {count} rows -> DefectDojo HTTP {code} {msg}")
        if MAX_PAGES and n >= MAX_PAGES:
            break
    print(f"  total processed: {total}")
