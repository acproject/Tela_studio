"""Report translation work without importing or starting Tela Studio."""

import argparse
import ast
from collections import defaultdict
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = "zh-CN"
IGNORED_DIRS = {"__pycache__", "node_modules", "vendor", "locales", "dist", "build"}
RAW_LOG_PREFIXES = ("[CMD]", "[ENV]", "[PROMPT UTF-8]", "[Traceback]")
HAN = re.compile(r"[\u3400-\u9fff]+")
ATTRS = {"title", "placeholder", "aria-label", "alt", "label"}
FIELDS = {"message", "detail", "description", "title", "reason", "label", "fix_label",
          "summary", "progress_text", "last_error", "driver_warn", "warning", "hint"}
CATALOG_FIELDS = {"name", "short_name", "short_sub", "desc", "badge"}
DATA = re.compile(
    r"""(?:https?://|[A-Za-z]:[\\/])[^<>"'\s）]+"""
    r"""|[^\s<>"'：，；（）]+?\.(?:safetensors|gguf|json|png|jpe?g|webp|mp4|mov|mkv|wav|mp3|flac|m4a|ogg)\b"""
    r"""|(?<!\w)--[A-Za-z0-9_-]+(?:=(?:"[^"]*"|'[^']*'|[^\s,，;；)）]+))?""",
    re.IGNORECASE,
)


@dataclass(frozen=True, order=True)
class Source:
    path: str
    line: int
    text: str
    key: str = ""


def add(found, path, line, text, key=""):
    text = unescape(text).strip()
    if text.startswith(RAW_LOG_PREFIXES):
        return
    if key or HAN.search(DATA.sub("", text)):
        found.add(Source(path, line, text, key))


class Markup(HTMLParser):
    void = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, path, found, line=1):
        super().__init__()
        self.path, self.found, self.offset = path, found, line - 1
        self.stack = []

    @property
    def line(self):
        return self.getpos()[0] + self.offset

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        inherited = self.stack[-1][1] if self.stack else False
        skip = inherited or "data-i18n-skip" in attrs or attrs.get("id") == "pCliOut"
        if not skip and tag not in {"script", "style"}:
            for name in sorted(ATTRS):
                if attrs.get(name):
                    add(self.found, self.path, self.line, attrs[name])
        if tag not in self.void:
            self.stack.append((tag, skip or tag in {"style", "textarea"}, attrs.get("data-i18n-key", "")))

    def handle_startendtag(self, tag, attributes):
        if tag not in self.void:
            self.handle_starttag(tag, attributes)
            self.handle_endtag(tag)
        else:
            self.handle_starttag(tag, attributes)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        tag, skip, key = self.stack[-1] if self.stack else ("", False, "")
        if skip:
            return
        if tag == "script":
            scan_js(self.path, data, self.found, self.line)
        elif data.strip():
            add(self.found, self.path, self.line, data, key)


# Limit lexical JS detection to UI sinks and markup rather than every literal.
JS_TOKEN = re.compile(
    r"""(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)"""
    r"""|(?P<regex>/(?:\\.|\[[^\]\n]*\]|[^/\\\n])+/[dgimsuvy]*(?=\s*[;,.)]))"""
    r"""|(?P<string>"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\x60(?:\\[\s\S]|[^\x60\\])*\x60)"""
    r"""|(?P<end>;|\n)"""
)
JS_UI = re.compile(
    r"\b(?:toast|alert|confirm|prompt|setFieldHint|setTxt|I18n\.text|showRunningTask)\s*\(|"
    r"\b(?:textContent|innerText|innerHTML|placeholder|title)\s*(?:\+=|=(?!=))"
    r"""|\bsetAttribute\s*\(\s*['"](?:title|aria-label|placeholder|alt|label)['"]"""
    r"\b|(?:^|[{,])\s*(?:title|label|message|description|badge)\s*:"
)
JS_DATA = re.compile(
    r"""(?:['"])?\b(?:orig_name|filename|checkpoint|prompt(?:_neg)?|command|cli_args|model_id)['"]?\s*:\s*$"""
    r"""|\b(?:syncVidField|syncImgField)\s*\(\s*['"]prompt['"]\s*,"""
)
INTERPOLATION = re.compile(r"\$\{(?:[^{}]|\{[^{}]*\})*\}")
JS_ESCAPE = re.compile(r"""\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[nt'"\\])""")
JS_CHOICE = re.compile(r"""[?:]\s*(?:"((?:\\.|[^"\\])*)"|'((?:\\.|[^'\\])*)')""")


def decode_js(value):
    def decode(match):
        escape = match[1]
        if len(escape) > 1:
            return chr(int(escape[1:], 16))
        return {"n": "\n", "t": "\t"}.get(escape, escape)

    return JS_ESCAPE.sub(decode, value)


def scan_js(path, text, found, line=1):
    cursor, context, include = 0, "", False
    for token in JS_TOKEN.finditer(text):
        context += text[cursor:token.start()]
        cursor = token.end()
        if token.lastgroup == "comment":
            include |= "i18n: include" in token[0]
        elif token.lastgroup == "end":
            if token[0] == ";" or not (re.search(r"[=(?:,+]\s*$", context) or
                                       re.match(r"\s*[?:+]", text[cursor:])):
                context, include = "", include and not context.strip()
        elif token.lastgroup == "string":
            value = decode_js(token[0][1:-1])
            locus = line + text.count("\n", 0, token.start())
            template = token[0].startswith("\x60")
            slots = INTERPOLATION.findall(value) if template else []
            visible = INTERPOLATION.sub("{}", value) if slots else value
            markup = re.search(r"<[A-Za-z][\w-]*(?:\s|>)", visible)
            if not JS_DATA.search(context) and (markup or include or JS_UI.search(context)):
                if markup:
                    Markup(path, found, locus).feed(visible)
                else:
                    for part in visible.split("{}") if slots else [visible]:
                        add(found, path, locus, part)
                for slot in slots:
                    for double, single in JS_CHOICE.findall(slot):
                        add(found, path, locus, double or single)
            context += token[0] if len(token[0]) < 240 else "''"
            include = False


def name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def strings(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node
    elif isinstance(node, ast.JoinedStr):
        first = node.values[0] if node.values else None
        if isinstance(first, ast.Constant) and first.value.lstrip().startswith(RAW_LOG_PREFIXES):
            return
        for part in node.values:
            if isinstance(part, ast.Constant):
                yield part
            elif isinstance(part.value, (ast.IfExp, ast.BoolOp)):
                yield from strings(part.value)
    elif isinstance(node, ast.IfExp):
        yield from strings(node.body)
        yield from strings(node.orelse)
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        yield from strings(node.left)
        yield from strings(node.right)
    elif isinstance(node, ast.BoolOp):
        for part in node.values:
            yield from strings(part)


def scan_python(path, text, found):
    tree = ast.parse(text, filename=path)
    marked = {i for i, line in enumerate(text.splitlines(), 1) if "# i18n: include" in line}
    for node in ast.walk(tree):
        candidates = []
        if isinstance(node, ast.Call):
            func = name(node.func)
            if func in {"log", "RuntimeError", "HTTPException"}:
                candidates.extend(node.args[:1])
            elif func == "start_task":
                candidates.extend(node.args[1:2])
            elif func == "message" and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    key = "" if HAN.search(arg.value) else arg.value
                    add(found, path, arg.lineno, arg.value if not key else "", key)
            candidates.extend(kw.value for kw in node.keywords if kw.arg in FIELDS)
        elif isinstance(node, ast.Dict):
            fields = FIELDS
            if path.endswith(("/model_registry.py", "/catalog/definitions.py")) or any(
                isinstance(key, ast.Constant) and key.value == "builtin" for key in node.keys
            ):
                fields = fields | CATALOG_FIELDS
            candidates.extend(value for key, value in zip(node.keys, node.values)
                              if isinstance(key, ast.Constant) and key.value in fields)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(name(target) in FIELDS for target in targets):
                candidates.append(node.value)
        if getattr(node, "lineno", None) in marked:
            candidates.extend([node, *ast.iter_child_nodes(node)])
        for candidate in candidates:
            for part in strings(candidate):
                add(found, path, part.lineno, part.value)


def scan(sources):
    found = set()
    for path, text in sources.items():
        if path.endswith(".html"):
            Markup(path, found).feed(text)
        elif path.endswith((".js", ".mjs", ".cjs")):
            scan_js(path, text, found)
        elif path.endswith(".py"):
            scan_python(path, text, found)
        else:
            for line, value in enumerate(text.splitlines(), 1):
                for match in re.finditer(r"""Get-StudioMessage\s+['"]([^'"]+)['"]""", value):
                    add(found, path, line, "", match[1])
                if re.match(r"\s*(?:Write-(?:Host|Warning|Error)|title|echo)\b", value, re.IGNORECASE):
                    message = re.split(r"\s+-ForegroundColor\b", value, maxsplit=1)[0]
                    message = re.sub(r"^\s*\S+\s*", "", message).strip().strip("\"'")
                    add(found, path, line, message)
    return sorted(found)


def source_file(path):
    parts = path.split("/")
    # Exclude self-contained experimental infinite canvas bundle; canvas_routes.py & #btnOpenCanvas remain audited.
    return (parts[0] == "studio" and not IGNORED_DIRS.intersection(parts)
            and not path.startswith("studio/static/canvas/")
            and (path.endswith((".py", ".ps1")) or
                 (path.startswith("studio/static/") and path.endswith((".html", ".js", ".mjs", ".cjs")))))


def read_sources(root, git_ref=None):
    if git_ref is None:
        result = {}
        for directory, subfolders, files in os.walk(root / "studio", followlinks=False):
            subfolders[:] = sorted(set(subfolders) - IGNORED_DIRS)
            for file in sorted(files):
                path = Path(directory) / file
                relative = path.relative_to(root).as_posix()
                if source_file(relative) and not path.is_symlink():
                    result[relative] = path.read_text(encoding="utf-8-sig")
        return result

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args]).decode("utf-8")

    commit = git("rev-parse", "--verify", "--end-of-options", git_ref + "^{commit}").strip()
    paths = git("ls-tree", "-r", "-z", "--name-only", commit, "--", "studio").split("\0")
    return {path: git("show", f"{commit}:{path}").lstrip("\ufeff") for path in paths if source_file(path)}


def read_dictionaries(root):
    locales, issues = {}, []
    for path in sorted((root / "studio/static/locales").glob("*.json")):
        locale = path.stem

        def collect_pairs(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    issues.append({"locale": locale, "key": key, "issue": "duplicate key"})
                result[key] = value
            return result

        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=collect_pairs)
        except ValueError as exc:
            issues.append({"locale": locale, "issue": f"invalid JSON: {exc}"})
            raw = {}
        if not isinstance(raw, dict):
            issues.append({"locale": locale, "issue": "expected an object"})
            raw = {}
        locales[locale] = {}
        for key, value in raw.items():
            if not key.strip() or not isinstance(value, str) or not value.strip():
                issues.append({"locale": locale, "key": key, "issue": "expected a nonempty key and string"})
            else:
                locales[locale][key] = value
    for required in (BASE, "en"):
        if required not in locales:
            issues.append({"locale": required, "issue": "dictionary file missing"})
            locales[required] = {}
    base = locales[BASE]
    for locale, dictionary in locales.items():
        if locale == BASE:
            continue
        for key in sorted(base.keys() - dictionary.keys()):
            issues.append({"locale": locale, "key": key, "issue": "missing Chinese dictionary key"})
        for key in sorted(dictionary.keys() - base.keys()):
            if not HAN.search(key):
                issues.append({"locale": locale, "key": key, "issue": "key has no Chinese source entry"})
    return locales, issues


def contextual_pattern(dictionary):
    phrases = sorted((key for key in dictionary if HAN.search(key) and not HAN.fullmatch(key)),
                     key=lambda key: (-len(key), key))
    return re.compile("|".join(map(re.escape, phrases))) if phrases else None


def missing_parts(text, dictionary, pattern):
    if text in dictionary:
        return set()
    text = DATA.sub(" ", text)
    if pattern:
        text = pattern.sub(" ", text)
    return {part for part in HAN.findall(text) if part not in dictionary}


def changes(before, after):
    """Compare stable keys first, then suggest likely wording changes in the same file."""
    stable = {(s.path, s.key): s for s in before if s.key and s.text}
    result = []
    for s in after:
        old = stable.get((s.path, s.key))
        if old and s.text and old.text != s.text:
            result.append({"before": asdict(old), "after": asdict(s), "match": "stable key"})
    old_values = {(s.path, s.text) for s in before if not s.key}
    new_values = {(s.path, s.text) for s in after if not s.key}
    removed = defaultdict(list)
    for s in before:
        if not s.key and (s.path, s.text) not in new_values:
            removed[s.path].append(s)
    seen = set()
    for s in after:
        identity = (s.path, s.text)
        if s.key or identity in seen or identity in old_values:
            continue
        seen.add(identity)
        candidates = [(SequenceMatcher(None, old.text, s.text).ratio(), old)
                      for old in removed[s.path]]
        if candidates:
            score, old = max(candidates, key=lambda item: (item[0], -abs(item[1].line - s.line)))
            if score >= 0.70:
                result.append({"before": asdict(old), "after": asdict(s), "match": "similar wording"})
    return result


def audit(root, git_ref=None, runtime_missing=(), runtime_locale="en"):
    sources = read_sources(root)
    found = scan(sources)
    locales, issues = read_dictionaries(root)
    if runtime_locale not in locales or runtime_locale == BASE:
        raise ValueError("select a target dictionary for --runtime-locale")
    missing = defaultdict(list)
    runtime, matched_runtime = set(runtime_missing), set()
    for locale, dictionary in locales.items():
        pattern = contextual_pattern(dictionary)
        for item in found:
            if item.key:
                if item.key not in dictionary:
                    missing[locale, item.key].append(asdict(item))
                if (locale == BASE and item.text and item.key in dictionary
                        and dictionary[item.key] != item.text):
                    issues.append({"locale": locale, "key": item.key, "issue": "Chinese label differs from dictionary",
                                   "source": asdict(item)})
            elif locale != BASE:
                # Chinese visible source remains the fallback for unkeyed UI.
                parts = missing_parts(item.text, dictionary, pattern)
                if locale == runtime_locale:
                    matched_runtime.update(parts & runtime)
                for part in sorted(parts):
                    missing[locale, part].append(asdict(item))

    # Search all source text for indirect references before suggesting unused keys.
    corpus = "\n".join([*(unescape(text).replace("\\n", "\n") for text in sources.values()),
                        *(s.text for s in found), *(s.key for s in found)])
    unused = {locale: sorted(key for key in dictionary if key not in corpus)
              for locale, dictionary in locales.items()}
    before = scan(read_sources(root, git_ref)) if git_ref else []
    prior = {(s.path, s.text, s.key) for s in before}
    current = {(s.path, s.text, s.key) for s in found}
    new, removed = [], []
    if git_ref:
        for items, other, target in ((found, prior, new), (before, current, removed)):
            seen = set()
            for item in items:
                identity = (item.path, item.text, item.key)
                if identity not in other and identity not in seen:
                    target.append(asdict(item))
                    seen.add(identity)
    return {
        "scanned_strings": len(found),
        "baseline": git_ref,
        "missing": [{"locale": locale, "key": key, "sources": locations,
                     "seen_at_runtime": locale == runtime_locale and key in matched_runtime}
                    for (locale, key), locations in sorted(missing.items())],
        "changed": changes(before, found) if git_ref else [],
        "new_source": new,
        "removed_source": removed,
        "possibly_unused": unused,
        "inconsistencies": issues,
        "runtime_unmatched_count": len(runtime - matched_runtime),
    }


def print_report(report):
    print(f"Scanned {report['scanned_strings']} presentation strings.")
    print(f"\nMissing translations ({len(report['missing'])})")
    for item in report["missing"]:
        source = item["sources"][0]
        runtime = " [seen at runtime]" if item["seen_at_runtime"] else ""
        print(f"  {item['locale']} {source['path']}:{source['line']} {item['key']}{runtime}")
        if source["text"] and source["text"] != item["key"]:
            print(f"    Context: {source['text']}")
    if report["baseline"]:
        print(f"\nChanged source strings vs {report['baseline']} ({len(report['changed'])})")
        for item in report["changed"]:
            before, after = item["before"], item["after"]
            print(f"  {after['path']}:{after['line']} ({item['match']}) {before['text']} -> {after['text']}")
        for field, heading in (("new_source", "New or edited source text"), ("removed_source", "Removed source text")):
            print(f"\n{heading} ({len(report[field])})")
            for item in report[field]:
                print(f"  {item['path']}:{item['line']} {item['text'] or item['key']}")
    else:
        print("\nChanged source strings: pass --since with the pre-merge Git ref to compare.")
    print(f"\nDictionary inconsistencies ({len(report['inconsistencies'])})")
    for item in report["inconsistencies"]:
        print(f"  {item['locale']} {item.get('key', '')}: {item['issue']}")
    print("\nPossibly unused entries (review before removing)")
    for locale, keys in report["possibly_unused"].items():
        print(f"  {locale} ({len(keys)}): " + ", ".join(keys))
    if report["runtime_unmatched_count"]:
        print(f"\nIgnored {report['runtime_unmatched_count']} runtime entries without an unresolved source match.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", metavar="REF", help="compare source wording with a pre-merge Git revision")
    parser.add_argument("--json", action="store_true", help="emit a machine-readable report")
    parser.add_argument("--runtime-missing", type=Path, help="JSON array exported from I18n.missing")
    parser.add_argument("--runtime-locale", default="en", help="target locale used for the runtime capture")
    args = parser.parse_args()
    try:
        runtime = json.loads(args.runtime_missing.read_text(encoding="utf-8-sig")) if args.runtime_missing else []
        if not isinstance(runtime, list) or not all(isinstance(value, str) for value in runtime):
            raise ValueError("runtime diagnostics must be a JSON array of strings")
        report = audit(ROOT, args.since, runtime, args.runtime_locale)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"Localization audit failed: {exc}\n")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)


if __name__ == "__main__":
    main()
