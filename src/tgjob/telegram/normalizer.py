import hashlib
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from tgjob.common.constants import TRACKING_QUERY_PARAMETERS
from tgjob.telegram.entities import PublicMessage

URL_RE = re.compile(r"https?://[^\s<>\]\[(){}\"']+", re.IGNORECASE)
MENTION_RE = re.compile(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{4,31}\b")
HASHTAG_RE = re.compile(r"(?<!\w)#[\w-]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    text: str
    normalized_text: str
    content_hash: str
    urls: list[str]
    mentions: list[str]
    hashtags: list[str]


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line).casefold()


def canonicalize_url(url: str) -> str:
    cleaned = url.rstrip(".,;:!?")
    parsed = urlsplit(cleaned)
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.casefold() not in TRACKING_QUERY_PARAMETERS
    ]
    return urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, urlencode(query), "")
    )


def normalize_message(message: PublicMessage) -> NormalizedMessage:
    normalized = normalize_text(message.text)
    regex_urls = [canonicalize_url(match.group()) for match in URL_RE.finditer(message.text)]
    entity_urls = [
        canonicalize_url(value)
        for value in message.entity_urls
        if urlsplit(value).scheme.casefold() in {"http", "https"}
    ]
    mentions = [
        value.casefold() for value in (*message.entity_mentions, *MENTION_RE.findall(message.text))
    ]
    hashtags = [
        value.casefold() for value in (*message.entity_hashtags, *HASHTAG_RE.findall(message.text))
    ]
    return NormalizedMessage(
        text=message.text,
        normalized_text=normalized,
        content_hash=hashlib.sha256(normalized.encode()).hexdigest(),
        urls=list(dict.fromkeys((*entity_urls, *regex_urls))),
        mentions=list(dict.fromkeys(mentions)),
        hashtags=list(dict.fromkeys(hashtags)),
    )
