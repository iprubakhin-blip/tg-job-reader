from datetime import datetime, timedelta

from tgjob.common.datetime_utils import utc_now
from tgjob.telegram.entities import PublicChannel, PublicMessage
from tgjob.telegram.fake_reader import FakePublicTelegramReader

DEMO_CHANNELS = (
    ("angularjobs", "Angular Jobs", ["angular", "frontend"], ["global"]),
    ("nodejobs", "Node.js Jobs", ["nodejs", "backend"], ["global"]),
    ("pythonjobs", "Python Jobs", ["python", "backend"], ["eu"]),
    ("remotejobs", "Remote Jobs", ["remote"], ["global"]),
    ("agenticjobs", "Agentic Engineering", ["ai", "agents"], ["global"]),
)

REPOST_TEXT = "Remote Angular and Node.js developer role. TypeScript, NestJS, Claude Code."


def _ts(hours_ago: int) -> datetime:
    return utc_now() - timedelta(hours=hours_ago)


def demo_channels() -> list[tuple[PublicChannel, list[str], list[str], list[PublicMessage]]]:
    now_posts = {
        "angularjobs": [
            PublicMessage(1, _ts(1), REPOST_TEXT),
            PublicMessage(2, _ts(5), "Senior Angular engineer, RxJS, standalone components."),
            PublicMessage(3, _ts(12), "Frontend vacancy: TypeScript, Angular 19, Tailwind."),
        ],
        "nodejobs": [
            PublicMessage(1, _ts(2), REPOST_TEXT),
            PublicMessage(2, _ts(8), "NestJS backend, PostgreSQL, job queue with Redis."),
            PublicMessage(3, _ts(20), "Node.js vacancy: Fastify, GraphQL, AWS."),
        ],
        "pythonjobs": [
            PublicMessage(1, _ts(3), "Python FastAPI engineer, SQLAlchemy 2, pytest, MCP tools."),
            PublicMessage(2, _ts(9), "Вакансия: разработчик Python, asyncio, SQLite/FTS."),
            PublicMessage(3, _ts(15), "Backend Python, security-minded, read-only integrations."),
        ],
        "remotejobs": [
            PublicMessage(1, _ts(4), "Remote TypeScript full-stack, Cursor, agentic workflows."),
            PublicMessage(2, _ts(7), "Remote vacancy: Angular разработчик, English, CET overlap."),
        ],
        "agenticjobs": [
            PublicMessage(1, _ts(6), "Claude Code / MCP gateway engineer, tool allowlists."),
            PublicMessage(2, _ts(10), "Staff engineer: agentic coding, evals, sandboxing."),
        ],
    }
    packed = []
    for index, (username, title, categories, regions) in enumerate(DEMO_CHANNELS, start=1):
        packed.append(
            (
                PublicChannel(index, username, title, True, False),
                categories,
                regions,
                now_posts[username],
            )
        )
    return packed


def build_demo_reader() -> FakePublicTelegramReader:
    channels = []
    messages: dict[str, list[PublicMessage]] = {}
    for channel, _categories, _regions, posts in demo_channels():
        channels.append(channel)
        messages[channel.username] = posts
    return FakePublicTelegramReader(channels, messages)
