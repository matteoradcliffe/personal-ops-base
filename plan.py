"""Editable local intentions, separate from operational course and calendar records."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
import re


PRIVATE_SECTION_MARKER = "<!-- private -->"


@dataclass(frozen=True)
class EditablePlanSection:
    index: int
    title: str
    body: str
    private: bool = False


class PersonalPlan:
    def __init__(self, path: Path):
        self.path = path
        self._lock = RLock()

    def read(self) -> tuple[str, str]:
        with self._lock:
            content = self.path.read_text(encoding="utf-8") if self.path.exists() else "# Timeline & Wishlist\n"
            return content, hashlib.sha256(content.encode("utf-8")).hexdigest()

    def save(self, content: str, revision: str) -> None:
        content = self._compact_spacing(content)
        if not content.strip() or len(content.encode("utf-8")) > 100_000:
            raise ValueError("Enter a plan between 1 and 100,000 bytes.")
        with self._lock:
            previous, current_revision = self.read()
            if revision != current_revision:
                raise ValueError("The plan changed since you opened it. Copy your edits, then reload before saving.")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.with_suffix(".md.bak").write_text(previous, encoding="utf-8")
            temporary = self.path.with_suffix(".md.tmp")
            temporary.write_text(content, encoding="utf-8")
            temporary.replace(self.path)

    @staticmethod
    def _compact_spacing(content: str) -> str:
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        content = "\n".join(line.rstrip() for line in content.splitlines())
        content = re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", content)
        return re.sub(r"(?m)^(\s*[-*+] .+)\n\n(?=\s*[-*+] )", r"\1\n", content)

    @staticmethod
    def sections(content: str) -> tuple[EditablePlanSection, ...]:
        matches = tuple(re.finditer(r"(?m)^##[ \t]+([^\n]+)\n?", content))
        sections = []
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
            body = content[match.end():end].strip()
            private = body.startswith(PRIVATE_SECTION_MARKER)
            if private:
                body = body[len(PRIVATE_SECTION_MARKER):].strip()
            sections.append(
                EditablePlanSection(index, match.group(1).strip(), body, private)
            )
        return tuple(sections)

    def update_section(self, index: int, title: str, body: str, revision: str) -> None:
        title = title.strip()
        body = self._compact_spacing(body).strip()
        if not title or "\n" in title or len(title) > 200:
            raise ValueError("Enter a section title between 1 and 200 characters.")
        if len(body.encode("utf-8")) > 50_000:
            raise ValueError("Keep each section under 50,000 bytes.")
        with self._lock:
            content, current_revision = self.read()
            if revision != current_revision:
                raise ValueError("The plan changed since you opened it. Copy your edits, then reload before saving.")
            sections = list(self.sections(content))
            if index < 0 or index >= len(sections):
                raise ValueError("That plan section no longer exists. Reload and try again.")
            sections[index] = EditablePlanSection(index, title, body, sections[index].private)
            first_section = re.search(r"(?m)^##[ \t]+", content)
            preamble = content[:first_section.start()].strip() if first_section else content.strip()
            blocks = [preamble] if preamble else []
            blocks.extend(
                (f"## {section.title}\n"
                 + (PRIVATE_SECTION_MARKER + "\n" if section.private else "")
                 + section.body).rstrip() for section in sections
            )
            self.save("\n\n".join(blocks).rstrip() + "\n", revision)
