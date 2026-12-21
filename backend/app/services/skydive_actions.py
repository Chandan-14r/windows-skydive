"""Deterministic, visible-control actions for chat, calls and comments."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit


def clean_contact_query(raw: str) -> str:
    """Normalize conversational WhatsApp contact references:
    'my mom' -> 'mom', 'ccns group' -> 'ccns', 'the CCNS group chat' -> 'CCNS'.
    """
    cleaned = " ".join(str(raw or "").strip().strip("\"'“”").split())
    if not cleaned:
        return ""
    if cleaned.casefold() in ("myself", "me", "self"):
        return cleaned
    cleaned = re.sub(r"^(?:my|the|a|an)\s+", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(
        r"\s+(?:group\s+chat|whatsapp\s+group|wa\s+group|group|chat|contact|conversation|channel|dm)$",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    cleaned = re.sub(r"^(?:the|my)\s+", "", cleaned, flags=re.I).strip()
    return cleaned or " ".join(str(raw or "").strip().split())


def parse_social(text: str, *, whatsapp_active: bool = False) -> dict | None:
    text = re.sub(r"^(?:(?:and then|and|now|next|then|also)[, ]+)+", "", text, flags=re.I)
    wa = r"whats[ '’]?app(?: beta)?"
    start = rf"(?:(?:(?:open|launch|start|in|on) )?{wa}(?:,? (?:and then|and|then) |[:,]? ))?"
    end = rf"(?: (?:in|on|via|using) {wa})?"
    call = re.fullmatch(start + r"(?:(?:make|start|place) (?:a )?)?(?:(video|voice|audio) )?call (?:to )?(.+?)" + end + r"[.!?]*", text, re.I)
    if call:
        name = clean_contact_query(call[2].strip())
        if re.search(r"\b(?:and|then|or|via|on|using|in|somebody|someone|them|him|her|me|back)\b", name, re.I):
            return {"kind": "social_unclear", "reason": "Say one full WhatsApp contact name, for example 'Call Alex Chen'."}
        return {"kind": "whatsapp_call", "contact": name, "message": "",
                "call": "video" if (call[1] or "").lower() == "video" else "voice"}
    explicit = re.search(rf"\b{wa}\b", text, re.I)
    if explicit or whatsapp_active:
        # Handle "open and send msg to ccns group" / "open and send msg to ccns group saying hi"
        open_and_send = re.fullmatch(
            start + r"open(?: (?:the )?(?:chat|group))?(?:,? and|,)? (?:send|type|write|draft) (?:(?:a |the )?(?:msg|message|text) )?to (.+?)"
            + end + r"(?:(?: saying | that says |: )(.+))?[.!?]*",
            text,
            re.I,
        )
        if open_and_send and not re.search(rf"\b{wa}\b", open_and_send[1], re.I):
            msg_body = (open_and_send[2] or "").strip()
            return {
                "kind": "whatsapp_send",
                "contact": clean_contact_query(open_and_send[1]),
                "message": msg_body,
            }
        # Bind the destination before considering a generic "type in app" action.
        addressed = re.fullmatch(
            start + r"(?:type|write|draft|send|enter) (.+?) (?:in|into|on) (?:the )?"
            + rf"(?:{wa} )?(?:chat|conversation|group) (?:with|for) (.+?)" + end + r"[.!?]*", text, re.I)
        if addressed:
            return {"kind": "whatsapp_send", "contact": clean_contact_query(addressed[2]), "message": addressed[1]}
        lookup = re.fullmatch(start + r"(?:search(?: for)?|find|open (?:the )?(?:chat|group) (?:with|for)) (.+?)" + end + r"[.!?]*", text, re.I)
        if lookup and not re.search(rf"\b{wa}\b", lookup[1], re.I) and not re.search(r"\b(?:and|then|send|type|write|message)\b|,", lookup[1], re.I):
            return {"kind": "whatsapp_send", "contact": clean_contact_query(lookup[1]), "message": ""}
        search = re.fullmatch(start + r"(?:search(?: for)?|find|open(?: (?:the )?(?:chat|group) with)?|(?:click|tap)(?: on)? (?:the )?(?:chat|group) (?:with|for)) (.+?)" + end
                              + r"(?:,? (?:and then|and|then) |, )(?:send|type|write|draft|message) (.+?)" + end, text, re.I)
        message = re.fullmatch(start + r"(?:(?:draft|send|write) (?:a |the )?(?:msg|message|text) (?:to|for)|message|text) (.+?)"
                               + end + r"(?: saying | that says |: |, )(.+?)" + end, text, re.I)
        match = (
            search if (search and not re.search(rf"\b{wa}\b", search[1], re.I))
            else message if (message and not re.search(rf"\b{wa}\b", message[1], re.I))
            else None
        )
        if match:
            body = re.sub(r"^(?:(?:a|the) )?(?:msg|message|text)(?: saying| that says)?[: ]+", "", match[2], flags=re.I)
            body = re.sub(r"^(?:him|her|them) (?:a |the )?(?:msg|message|text)(?: saying| that says)?[: ]+", "", body, flags=re.I)
            return {"kind": "whatsapp_send", "contact": clean_contact_query(match[1]), "message": body}
        addressed = re.fullmatch(start + r'(?:send|type|write|draft|dm) ("[^"]+"|“[^”]+”|.+?) to (.+?)'
                                 + end + r"[.!?]*", text, re.I)
        if addressed and not re.search(rf"\b{wa}\b", addressed[2], re.I):
            return {"kind": "whatsapp_send", "contact": clean_contact_query(addressed[2]), "message": addressed[1]}
        if re.fullmatch(start + r"send (?:it )?to .+", text, re.I):
            return {"kind": "social_unclear", "reason": "Please specify both the exact message and the new contact."}
    youtube = re.search(r"\byou ?tube\b", text, re.I)
    implicit = re.match(r"^(?:(?:add|write|post|leave|send|type) (?:a |the |this )?)?comment(?: saying| that says|:|$)", text, re.I)
    if (youtube or implicit) and re.search(r"\bcomment\b", text, re.I):
        text = re.sub(r"^((?:add|post|write|leave|send|type) (?:a |the |this )?)you ?tube comment", r"\1comment", text, flags=re.I)
        match = re.fullmatch(
            r"(?:(?:on|in) you ?tube,? )?(?:(?:add|write|post|leave|send|type) (?:a |the |this )?)?comment"
            r"(?: (?:on|to|in|under) (?:this |the |current )?you ?tube(?: video| short)?)?"
            r"(?: saying| that says)?[: ,]+(.+?)(?: (?:on|in) (?:this |the )?you ?tube(?: video| short)?)?"
            r"(?:,? (?:and|then) (?:post|send|submit)(?: it)?[.!?]*)?", text, re.I)
        if match:
            body = match[1].strip()
            if not re.match(r"^(?:on|under|in|and|then|to|send|post|it)\b", body, re.I):
                if len(body) > 1 and body[0] in "\"'“" and body[-1] in "\"'”":
                    body = body[1:-1]
                if body:
                    return {"kind": "youtube_comment", "message": body, "active_only": not youtube}
        if not re.match(r"^(?:click|tap|scroll|find|search)\b", text, re.I):
            return {"kind": "social_unclear", "reason": 'Please give the exact text, e.g. Add a YouTube comment saying "Great video!"'}
    return None


def unique(items, pattern, roles=("button", "splitbutton")):
    hits = [c for c in items if c.get("source") == "foreground" and c.get("enabled", True)
            and c.get("control_type") in roles and re.fullmatch(pattern, c["name"].strip(), re.I)]
    return hits[0] if len(hits) == 1 else None


def recipient(items):
    names = set()
    for item in items:
        if item.get("source") != "foreground":
            continue
        if item.get("editable"):
            match = re.fullmatch(r"type a message to[: ]+(.+)", item["name"], re.I)
        elif item["control_type"] in ("button", "splitbutton"):
            match = re.fullmatch(r"(?:(?:contact|group) info(?:rmation)?|profile details)(?: for)?[: ,]+(.+)", item["name"], re.I)
        else:
            continue
        if not match and item["control_type"] in ("button", "splitbutton"):
            match = re.fullmatch(r"(.+?)[, ]+(?:click (?:here )?for (?:contact|group) info|view profile)", item["name"], re.I)
        if match:
            names.add(match[1].strip())
    return next(iter(names)) if len(names) == 1 else ""


def same_name(name, requested):
    if not name or not requested:
        return False
    if requested.casefold() in ("myself", "me", "self"):
        return name.casefold().endswith("(you)")
    n_raw = name.strip().casefold()
    r_raw = requested.strip().casefold()
    if n_raw == r_raw:
        return True
    # Normalized conversational match: "CCNS" <-> "ccns group", "Mom" <-> "my mom"
    n_clean = clean_contact_query(name).casefold()
    r_clean = clean_contact_query(requested).casefold()
    if n_clean and r_clean and n_clean == r_clean:
        return True
    return False


def _fuzzy_contact_score(candidate: str, requested: str) -> float:
    cand = clean_contact_query(candidate).casefold()
    req = clean_contact_query(requested).casefold()
    if not cand or not req:
        return 0.0
    if cand == req:
        return 100.0
    # Never fuzzy-match short names like "Mom" vs "Mommy" or prefix pairs like "Alex" vs "Alex Chen"
    if len(cand) < 5 or len(req) < 5:
        return 0.0
    if cand.split() and req.split() and cand.split()[0] == req.split()[0] and len(cand.split()) != len(req.split()):
        return 0.0
    try:
        from rapidfuzz import fuzz
        return float(fuzz.ratio(cand, req))
    except Exception:
        return 0.0


def possible_viewer(items):
    return any(c.get("control_type") == "button" and re.fullmatch(
        r"Close(?: (?:media|photo|image|video|pdf|document|attachment)(?: viewer| preview)?)?|X|×|✕",
        c.get("name", ""), re.I) for c in items)


def viewer_close(items):
    """Only accept a media label or an in-app X accompanied by viewer tools."""
    buttons = [c for c in items if c.get("source") == "foreground" and c.get("enabled", True)
               and c.get("control_type") == "button" and 0 < c.get("norm_x", 0) < 999
               and 0 < c.get("norm_y", 0) < 999]
    labelled = [c for c in buttons if re.fullmatch(
        r"close (?:media|photo|image|video|pdf|document|attachment)(?: viewer| preview)?", c["name"], re.I)]
    if labelled:
        return labelled[0] if len(labelled) == 1 else None
    if not any(re.fullmatch(r"zoom in|zoom out|rotate|download|next page|previous page|play|pause|mute|unmute",
                            c["name"], re.I) for c in buttons):
        return None
    return unique([c for c in buttons if c.get("in_document")], r"Close|X|×|✕")


def contact_row(items, contact, search=None):
    hits = []
    candidates = []
    search = search or search_edit(items)
    for item in items:
        if item.get("source") != "foreground" or not item.get("enabled", True) or item["control_type"] not in ("button", "listitem", "dataitem"):
            continue
        if search and (item["norm_y"] <= search["norm_y"] or abs(item["norm_x"]-search["norm_x"]) > 190):
            continue
        name = re.sub(r"^\d+ unread messages? ", "", item["name"], flags=re.I)
        head = re.split(r", |\n|\s+\d{1,2}:\d{2}\s*(?:AM|PM)?\b", name, 1, flags=re.I)[0]
        candidates.append((item, head if item["control_type"] == "dataitem" else name))
        if same_name(name, contact) or (item["control_type"] == "dataitem" and same_name(head, contact)):
            hits.append(item)
    # The same contact can be exposed as a data row and its inner button.
    if len(hits) == 2 and {h["control_type"] for h in hits} == {"dataitem", "button"}:
        row = next(h for h in hits if h["control_type"] == "dataitem")
        button = next(h for h in hits if h["control_type"] == "button")
        bounds = row.get("norm_bounds")
        if bounds and bounds[0] <= button["norm_x"] <= bounds[2] and bounds[1] <= button["norm_y"] <= bounds[3]:
            return row
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        return None
    # High-confidence unique fuzzy fallback (e.g. minor typos or "ccns group" -> "CCNS")
    scored = sorted(
        ((_fuzzy_contact_score(lbl, contact), it) for it, lbl in candidates),
        key=lambda pair: pair[0],
        reverse=True,
    )
    if scored and scored[0][0] >= 86.0:
        if len(scored) == 1 or (scored[0][0] - scored[1][0]) >= 10.0:
            return scored[0][1]
    return None


def search_edit(items):
    return unique(items, r"search(?: or start a new chat| chats?| contacts?| name,? number or @username| name or number)?",
                  ("edit", "combobox"))


def in_contact_picker(items):
    search = search_edit(items)
    return bool(search and unique(items, r"Back") and
                re.fullmatch(r"search (?:contacts?|name,? number or @username|name or number)", search["name"], re.I))


def verified_search(items, original, text):
    """WhatsApp replaces the placeholder name with its automation ID after typing."""
    matches = []
    for field in items:
        if (field.get("source") != "foreground" or not field.get("enabled", True)
                or field.get("control_type") != original["control_type"] or not field.get("focused")
                or field.get("value") != text):
            continue
        identity = original.get("automation_id")
        if identity:
            if field.get("automation_id") != identity:
                continue
        elif field.get("name") != original["name"]:
            continue
        if abs(field["norm_y"] - original["norm_y"]) <= 5 and abs(field["norm_x"] - original["norm_x"]) <= 50:
            matches.append(field)
    return matches[0] if len(matches) == 1 else None


def compose(items, youtube=False):
    pattern = r"(?:add a (?:public )?comment(?:…|\.\.\.)?|comment|contenteditable-root)" if youtube else r"(?:type a message(?: to[: ]+.+)?|message)"
    return unique(items, pattern, ("edit", "combobox"))


def video_id(items):
    bar = unique(items, r"address (?:bar|and search bar)(?: .*)?", ("edit", "combobox"))
    if not bar or not bar.get("value"):
        return ""
    raw = bar["value"]
    try:
        url = urlsplit(raw if "://" in raw else "https://" + raw)
        if url.scheme != "https" or url.hostname not in ("www.youtube.com", "youtube.com", "m.youtube.com"):
            return ""
        if url.path == "/watch":
            return parse_qs(url.query).get("v", [""])[0]
        if url.path.startswith("/shorts/"):
            return url.path.split("/")[2]
    except ValueError:
        pass
    return ""


def submit_button(items, editor, youtube=False):
    pattern = "Comment" if youtube else r"Send(?: message)?"
    def adjacent(button):
        box, target = editor.get("norm_bounds"), button.get("norm_bounds")
        if not youtube and box and target:
            # A wrapped composer can be tall or place Send on the line below.
            # Compare edges, not just centers. Reject buttons in another pane.
            beside = (target[0] >= box[2] - 15 and target[0] - box[2] <= 100
                      and target[1] <= box[3] + 8 and target[3] >= box[1] - 8)
            below = (0 <= target[1] - box[3] <= 35 and box[0] <= button["norm_x"] <= box[2] + 30)
            return beside or below
        return (abs(button["norm_y"] - editor["norm_y"]) < (150 if youtube else 65)
                and button["norm_x"] >= editor["norm_x"])
    return unique([c for c in items if adjacent(c)], pattern)
