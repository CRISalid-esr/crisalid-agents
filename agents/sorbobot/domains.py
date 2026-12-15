"""Domain exploration: what research domains cover (§5.4 of the spec). The only answer that displays full paths."""

from agents.sorbobot.config import SorbobotSettings
from agents.sorbobot.corrections import DomainResolver
from agents.sorbobot.topics import TopicFinder


class DomainExploration:
    def __init__(self, finder: TopicFinder, toolbox, settings: SorbobotSettings):
        self._finder = finder
        self._toolbox = toolbox
        self._settings = settings
        self._resolver = DomainResolver(finder, toolbox, settings)

    async def run(self, topic_text: str | None, domain_names: list[str] | None, facets=()) -> dict:
        extra: dict = {}
        if domain_names:
            resolution = await self._resolver.resolve(domain_names, suggest=True)
            topics = await self._finder.describe([name.uid for name in resolution.resolved])
            subject = None
            if resolution.unresolved:
                extra["unresolved"] = resolution.unresolved
            if resolution.candidates:
                extra["candidates"] = resolution.candidates
        else:
            selection = await self._finder.select(topic_text or "", list(facets or []))
            if selection.hint:
                return {"topic": topic_text, "domains": [], "hint": selection.hint}
            topics = sorted(selection.kept, key=lambda t: (-(t.judge_score or 0.0), -(t.similarity or 0.0), t.uid))
            subject = topic_text
            if selection.relaxed:
                extra["relaxed"] = True
        if not topics:
            return {"topic": subject, "domains": [], **({} if extra.get("candidates") else {"hint": "no_domain"}),
                    **extra}
        shown = topics[: self._settings.explore_max_domains]
        return {
            "topic": subject,
            "domains": [topic.as_domain(number).as_dict(with_path=True) for number, topic in enumerate(shown, 1)],
            **extra,
        }
