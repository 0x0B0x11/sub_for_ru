#!/usr/bin/env python3
"""
Translate all .srt subtitle files in a directory to Russian using a local Ollama server.

Requirements:
- Local Ollama server running at http://127.0.0.1:11434
- Model available: deepseek-r1:8b (customizable via --model)

Outputs:
- For each input file foo.srt, creates foo_ru.srt in the same directory.
- Skips files that already have a corresponding _ru.srt unless --force is set.

Notes:
- Only subtitle text lines are sent for translation. Indices and timecodes are preserved.
- Translates in chunks to balance speed and mapping fidelity.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import List, Dict, Tuple
from urllib import request, error


OLLAMA_URL_DEFAULT = "http://127.0.0.1:11434"


def debug(msg: str) -> None:
    sys.stderr.write(f"[DEBUG] {msg}\n")


def info(msg: str) -> None:
    print(msg, flush=True)


def load_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def save_text(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


Entry = Dict[str, object]


SRT_BLOCK_RE = re.compile(
    r"""
    (?:^|\n)             # block start at BOM or newline
    (\d+)               # index number
    \s*\n
    (\d{2}:\d{2}:\d{2},\d{3}\s+-->\s+\d{2}:\d{2}:\d{2},\d{3})  # time range
    \s*\n
    (.*?)               # text (non-greedy)
    (?=\n\s*\n|\Z)    # until blank line or end
    """,
    re.S | re.X,
)


def parse_srt(content: str) -> List[Entry]:
    entries: List[Entry] = []
    for m in SRT_BLOCK_RE.finditer(content.strip() + "\n\n"):
        idx = int(m.group(1))
        timerange = m.group(2).strip()
        text_block = m.group(3)
        # Normalize Windows newlines and strip trailing spaces
        lines = [ln.rstrip("\r") for ln in text_block.splitlines()]
        entries.append({"index": idx, "time": timerange, "lines": lines})
    # If no blocks matched, return empty and let caller handle
    return entries


def format_srt(entries: List[Entry]) -> str:
    blocks = []
    for e in entries:
        idx = e["index"]
        timerange = e["time"]
        lines = e.get("lines") or []
        block = f"{idx}\n{timerange}\n" + "\n".join(lines) + "\n\n"
        blocks.append(block)
    return "".join(blocks).rstrip() + "\n"


def chunk_entries(entries: List[Entry], max_chars: int = 4000, max_items: int = 40) -> List[List[Entry]]:
    chunks: List[List[Entry]] = []
    current: List[Entry] = []
    char_count = 0
    for e in entries:
        # Estimate char size for this entry's payload
        lines = e.get("lines") or []
        # include some overhead for tags
        size = sum(len(ln) for ln in lines) + 40
        if current and (len(current) >= max_items or char_count + size > max_chars):
            chunks.append(current)
            current = []
            char_count = 0
        current.append(e)
        char_count += size
    if current:
        chunks.append(current)
    return chunks


def build_prompt_for_chunk(chunk: List[Entry]) -> str:
    # Wrap each entry in tags to preserve mapping; include index for sanity.
    parts = [
        "You are a professional technical translator. Translate from English to Russian.",
        "Rules:",
        "- Preserve the number of lines per entry and their order.",
        "- Do NOT translate numeric indices or timecodes (they are not included).",
        "- Preserve inline formatting tags like <i>, <b>, <code>, <u>, <font>, and URLs; translate only their inner text.",
        "- Keep technical terms accurate; prefer common Russian DevOps terminology.",
        "- Do not add comments, explanations, or any reasoning such as <think> blocks.",
        "- Output ONLY the translated lines wrapped in the same <ENTRY n>...</ENTRY> structure, no extra text.",
        "Input entries:",
    ]
    for e in chunk:
        idx = e["index"]
        lines: List[str] = list(e.get("lines") or [])
        parts.append(f"<ENTRY {idx}>")
        parts.extend(lines if lines else [""])
        parts.append("</ENTRY>")
    parts.append("Output:")
    return "\n".join(parts)


def build_prompt_for_single_entry(e: Entry) -> str:
    idx = int(e["index"])  # type: ignore[assignment]
    lines: List[str] = list(e.get("lines") or [])
    parts = [
        "You are a professional technical translator. Translate from English to Russian.",
        "Rules:",
        "- Preserve the number of lines and their order.",
        "- Preserve inline formatting tags like <i>, <b>, <code>, <u>, <font>, and URLs; translate only their inner text.",
        "- Keep technical terms accurate; prefer common Russian DevOps terminology.",
        "- Do not add comments, explanations, or any reasoning such as <think> blocks.",
        "- Output ONLY the translated lines wrapped in the same <ENTRY n>...</ENTRY> structure, no extra text.",
        "Input entry:",
        f"<ENTRY {idx}>",
    ]
    parts.extend(lines if lines else [""])
    parts.append("</ENTRY>")
    parts.append("Output:")
    return "\n".join(parts)


def call_ollama_generate(ollama_url: str, model: str, prompt: str, temperature: float = 0.2, retries: int = 3, timeout: int = 120) -> str:
    url = f"{ollama_url.rstrip('/')}/api/generate"
    payload = {
        "model": model,
        "prompt": prompt,
        # System prompt to reinforce concise, no-reasoning behavior
        "system": "You are a professional EN->RU technical translator. Follow instructions precisely and output ONLY requested structure without any extra text or reasoning.",
        "stream": False,
        "options": {"temperature": temperature},
    }
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                obj = json.loads(body.decode("utf-8", errors="replace"))
                return obj.get("response", "")
        except error.HTTPError as e:
            last_err = e
            debug(f"HTTPError {e.code}: {e.read().decode(errors='ignore')}")
        except Exception as e:  # URLError, timeout, JSON, etc.
            last_err = e
            debug(f"Attempt {attempt} failed: {e}")
        # backoff
        time.sleep(1.5 * attempt)
    raise RuntimeError(f"Failed to call Ollama after {retries} attempts: {last_err}")


ENTRY_TAG_RE = re.compile(r"<ENTRY\s+(\d+)>\s*([\s\S]*?)\s*</ENTRY>")


FENCE_RE = re.compile(r"```[\s\S]*?```", re.S)
THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.S | re.I)


def clean_model_output(output: str) -> str:
    """Remove known unwanted sections like <think>...</think> and code fences.
    This helps when using reasoning models (e.g., deepseek-r1) that may emit
    hidden reasoning or fenced blocks despite prompt instructions.
    """
    cleaned = THINK_RE.sub("", output)
    cleaned = FENCE_RE.sub("", cleaned)
    return cleaned


def parse_translated_output(output: str) -> Dict[int, List[str]]:
    """Parse model output back into a mapping of index -> translated lines.
    The model should return blocks like:
      <ENTRY 12>
      line1
      line2
      </ENTRY>
    Return dict of {12: [line1, line2]}
    """
    output = clean_model_output(output)
    mapping: Dict[int, List[str]] = {}
    for m in ENTRY_TAG_RE.finditer(output):
        idx = int(m.group(1))
        body = m.group(2)
        # Normalize CRLF
        lines = [ln.rstrip("\r") for ln in body.splitlines()]
        mapping[idx] = lines
    return mapping


def translate_entries(entries: List[Entry], ollama_url: str, model: str, temperature: float, max_chars: int, max_items: int, retries: int, timeout: int) -> List[Entry]:
    translated: Dict[int, List[str]] = {}
    chunks = chunk_entries(entries, max_chars=max_chars, max_items=max_items)
    for i, ch in enumerate(chunks, 1):
        info(f" - Translating chunk {i}/{len(chunks)} with {len(ch)} entries ...")
        prompt = build_prompt_for_chunk(ch)
        output = call_ollama_generate(ollama_url, model, prompt, temperature=temperature, retries=retries, timeout=timeout)
        mapping = parse_translated_output(output)
        # Sanity: if an entry is missing, fallback to original lines to avoid corrupt SRT
        for e in ch:
            idx = int(e["index"])  # type: ignore[assignment]
            if idx in mapping and mapping[idx]:
                translated[idx] = mapping[idx]
            else:
                # Try single-entry fallback translation
                try:
                    sprompt = build_prompt_for_single_entry(e)
                    sout = call_ollama_generate(ollama_url, model, sprompt, temperature=temperature, retries=retries, timeout=timeout)
                    smap = parse_translated_output(sout)
                    if idx in smap and smap[idx]:
                        translated[idx] = smap[idx]
                    else:
                        translated[idx] = list(e.get("lines") or [])
                except Exception:
                    translated[idx] = list(e.get("lines") or [])
    # Build new entries list preserving order and times
    result: List[Entry] = []
    for e in entries:
        idx = int(e["index"])  # type: ignore[assignment]
        result.append({
            "index": idx,
            "time": e["time"],
            "lines": translated.get(idx, list(e.get("lines") or [])),
        })
    return result


def translate_chunk(ch: List[Entry], ollama_url: str, model: str, temperature: float, retries: int, timeout: int) -> Dict[int, List[str]]:
    """Translate a single chunk of entries and return mapping index -> translated lines.
    Includes single-entry fallback for any missing blocks.
    """
    prompt = build_prompt_for_chunk(ch)
    output = call_ollama_generate(ollama_url, model, prompt, temperature=temperature, retries=retries, timeout=timeout)
    mapping = parse_translated_output(output)
    result: Dict[int, List[str]] = {}
    for e in ch:
        idx = int(e["index"])  # type: ignore[assignment]
        if idx in mapping and mapping[idx]:
            result[idx] = mapping[idx]
        else:
            # fallback to single-entry call
            try:
                sprompt = build_prompt_for_single_entry(e)
                sout = call_ollama_generate(ollama_url, model, sprompt, temperature=temperature, retries=retries, timeout=timeout)
                smap = parse_translated_output(sout)
                if idx in smap and smap[idx]:
                    result[idx] = smap[idx]
                else:
                    result[idx] = list(e.get("lines") or [])
            except Exception:
                result[idx] = list(e.get("lines") or [])
    return result


def load_partial_translations(part_path: str, original_entries: List[Entry]) -> Dict[int, List[str]]:
    """Load an existing .part SRT and return mapping of indices already translated.
    We consider an entry translated if the lines in .part differ from the original
    English lines. This is a heuristic that works because we write original lines
    for untranslated entries into the .part file.
    """
    if not os.path.exists(part_path):
        return {}
    try:
        part_content = load_text(part_path)
        part_entries = parse_srt(part_content)
        if not part_entries:
            return {}
        # Build lookup for original lines
        orig_map: Dict[int, List[str]] = {int(e["index"]): list(e.get("lines") or []) for e in original_entries}
        translated: Dict[int, List[str]] = {}
        for e in part_entries:
            idx = int(e["index"])  # type: ignore[assignment]
            plines: List[str] = list(e.get("lines") or [])
            olines: List[str] = orig_map.get(idx, [])
            if plines != olines:
                translated[idx] = plines
        return translated
    except Exception:
        return {}


def check_ollama_up(ollama_url: str) -> Tuple[bool, str]:
    try:
        url = f"{ollama_url.rstrip('/')}/api/tags"
        with request.urlopen(url, timeout=5) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            return True, body
    except Exception as e:
        return False, str(e)


def process_file(path: str, ollama_url: str, model: str, temperature: float, force: bool, max_chars: int, max_items: int) -> None:
    if not path.lower().endswith(".srt"):
        return
    base, ext = os.path.splitext(path)
    out_path = f"{base}_ru{ext}"
    part_path = f"{base}_ru{ext}.part"
    if os.path.exists(out_path) and not force:
        info(f"Skip existing: {os.path.basename(out_path)}")
        return
    try:
        content = load_text(path)
        entries = parse_srt(content)
        if not entries:
            info(f"No entries parsed in {os.path.basename(path)}, skipping")
            return
        # Resume from .part if present
        translated: Dict[int, List[str]] = load_partial_translations(part_path, entries)
        if translated:
            info(f"Resuming from partial: {os.path.basename(part_path)} ({len(translated)}/{len(entries)} entries done)")
        else:
            info(f"Translating {os.path.basename(path)} ({len(entries)} entries) ...")

        # Prepare remaining entries
        remaining_entries: List[Entry] = [e for e in entries if int(e["index"]) not in translated]  # type: ignore[index]
        if not remaining_entries and not force:
            # nothing to do, finalize to out_path if missing
            final_entries: List[Entry] = []
            for e in entries:
                idx = int(e["index"])  # type: ignore[assignment]
                final_entries.append({"index": idx, "time": e["time"], "lines": translated.get(idx, list(e.get("lines") or []))})
            save_text(out_path, format_srt(final_entries))
            try:
                if os.path.exists(part_path):
                    os.remove(part_path)
            except Exception:
                pass
            info(f"Wrote: {os.path.basename(out_path)}")
            return

        # Process remaining entries in chunks and persist progress
        chunks = chunk_entries(remaining_entries, max_chars=max_chars, max_items=max_items)
        for i, ch in enumerate(chunks, 1):
            info(f" - Translating chunk {i}/{len(chunks)} with {len(ch)} entries ...")
            cmap = translate_chunk(
                ch,
                ollama_url,
                model,
                temperature,
                retries=ARGS.retries if 'ARGS' in globals() else 5,
                timeout=ARGS.timeout if 'ARGS' in globals() else 300,
            )
            translated.update(cmap)
            # write partial after each chunk
            partial_entries: List[Entry] = []
            for e in entries:
                idx = int(e["index"])  # type: ignore[assignment]
                if idx in translated:
                    partial_entries.append({"index": idx, "time": e["time"], "lines": translated[idx]})
                else:
                    partial_entries.append({"index": idx, "time": e["time"], "lines": list(e.get("lines") or [])})
            save_text(part_path, format_srt(partial_entries))
    # finalize
        final_entries: List[Entry] = []
        for e in entries:
            idx = int(e["index"])  # type: ignore[assignment]
            final_entries.append({"index": idx, "time": e["time"], "lines": translated.get(idx, list(e.get("lines") or []))})
        out_content = format_srt(final_entries)
        save_text(out_path, out_content)
        # cleanup part
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except Exception:
            pass
        info(f"Wrote: {os.path.basename(out_path)}")
    except Exception as e:
        info(f"ERROR processing {path}: {e}")


def list_srt_files(directory: str) -> List[str]:
    files = []
    for name in os.listdir(directory):
        if name.lower().endswith('.srt') and not name.lower().endswith('_ru.srt'):
            files.append(os.path.join(directory, name))
    files.sort()
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="Translate .srt subtitles to Russian using local Ollama")
    parser.add_argument("--dir", default=".", help="Directory containing .srt files (default: current)")
    parser.add_argument("--ollama-url", default=OLLAMA_URL_DEFAULT, help="Ollama server URL")
    parser.add_argument("--model", default="deepseek-r1:8b", help="Model name to use in Ollama")
    parser.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature")
    parser.add_argument("--force", action="store_true", help="Overwrite existing _ru.srt files")
    parser.add_argument("--max-chars", type=int, default=2500, help="Max characters per translation chunk")
    parser.add_argument("--max-items", type=int, default=25, help="Max entries per translation chunk")
    parser.add_argument("--timeout", type=int, default=300, help="HTTP timeout per request in seconds")
    parser.add_argument("--retries", type=int, default=5, help="Number of retry attempts for failed requests")
    args = parser.parse_args()
    global ARGS
    ARGS = args

    directory = os.path.abspath(args.dir)
    up, detail = check_ollama_up(args.ollama_url)
    if not up:
        info("ERROR: Ollama server is not reachable at %s" % args.ollama_url)
        info("Detail: %s" % detail)
        info("Ensure it's running and the model is pulled, e.g.: ollama pull %s" % args.model)
        return 2

    files = list_srt_files(directory)
    if not files:
        info("No .srt files found to translate.")
        return 0

    info(f"Found {len(files)} .srt files in {directory}")
    for i, path in enumerate(files, 1):
        info(f"[{i}/{len(files)}]")
        process_file(path, args.ollama_url, args.model, args.temperature, args.force, args.max_chars, args.max_items)

    info("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
