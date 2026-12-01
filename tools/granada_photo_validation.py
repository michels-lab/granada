"""Trusted FoamLens-only functional gate. No direct execution of candidate files."""
import os
from pathlib import Path
import re
import shutil
from granada_engine import quiet_process

TARGET = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
CONTRACT = Path(__file__).with_name("granada_photo_contract.cjs").resolve()
FAILURES = frozenset(("source-syntax", "commonjs-load", "browser-export", "exports", "default-off", "independent-options",
    "gradient-limits-units", "fractional-time", "missing-time", "invalid-legend",
    "invalid-axes", "axes-aspect-and-separation", "hd-proportional", "restore-on-error"))
BRIEF = (
    "Contract: metadata holds gradientStops [{offset,color}] covering 0..1 in order, "
    "minValue, maxValue, units, time, axesImage. options contains ONLY explicit true "
    "showLegend/showTime/showAxes (default off). Use createLinearGradient/addColorStop "
    "with exact offsets/colors; separate String(minValue), String(maxValue), units labels. "
    "Omit invalid/unknown values, never substitute defaults. Time label exactly "
    "'t = <time> s' (including 0). Draw supplied axesImage preserving aspect ratio. "
    "Proportional nonoverlapping panels, scale with canvas size, no resize. "
    "Use try/finally restore; no drawing if all options off. Guard CommonJS and browser exports. "
    "Return plain complete JavaScript only. Do not use import, require, process or DOM APIs. "
    "Use if (typeof module !== 'undefined') module.exports = api; "
    "if (typeof window !== 'undefined') window.FoamLensPhotoAnnotations = api."
)


def check(source):
    """Return known failed assertions; infrastructure failures never trigger repair."""
    if not isinstance(source, str) or not 0 < len(source.encode("utf-8")) <= 6000:
        raise ValueError("invalid candidate size")
    node = shutil.which("node")
    if not node or not CONTRACT.is_file():
        raise ValueError("functional verifier unavailable")
    # Do not pass connector tokens, model credentials, or user environment
    # into the isolated verifier. The executable path is already absolute.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
           if key in os.environ}
    result = quiet_process.run([node, "--permission", "--no-addons",
        "--max-old-space-size=64", "--allow-fs-read=" + str(CONTRACT), str(CONTRACT)],
        input=source, text=True, encoding="utf-8", errors="replace",
        capture_output=True, timeout=25, env=env)
    line = result.stdout.strip()
    if result.returncode == 0 and line == "PASS 12/12":
        return []
    if result.returncode == 1 and re.fullmatch(r"FAIL [a-z,-]+", line):
        failures = line[5:].split(",")
        if failures and set(failures) <= FAILURES:
            return failures
    raise ValueError("functional verifier failed or permission mode unavailable; no repair")


def build(generate, url, model, brief):
    """At most one repair, in memory; only a passing candidate is returned."""
    brief = brief + "\n" + BRIEF
    if model == "deepseek-coder:6.7b":
        # Use the reviewed baseline as an explicit input. No regeneration loop.
        reference = Path(__file__).with_name("granada_photo_positive_fixture.js").read_text(encoding="utf-8")
        if check(reference):
            raise ValueError("reviewed reference failed; stop before inference")
        try:
            code = generate(url, model, brief + "\nPreserve the working reference's behavior. Return complete file.",
                            source=reference.encode("utf-8"), target=TARGET)
        except (ValueError, SyntaxError) as error:
            # A malformed/truncated model response cannot replace a verified reference.
            print("photo model response rejected: " + type(error).__name__, flush=True)
            code = None
        if code is not None and not check(code):
            print("PHOTO_PROVENANCE=model-assisted", flush=True)
            return code
        # Explicit provenance: this is deterministic recovery, not model success.
        print("PHOTO_PROVENANCE=reviewed-reference", flush=True)
        return reference
    code = generate(url, model, brief, target=TARGET)
    failed = check(code)
    if failed:
        print("photo first candidate rejected: " + str(len(failed)) + " failed checks", flush=True)
        code = generate(url, model, brief, source=code.encode("utf-8"),
                        feedback="Failed trusted assertions: " + ",".join(failed), target=TARGET)
        failed = check(code)
        if failed:
            raise ValueError("photo contract failed after one repair: " + ",".join(failed))
        print("photo contract passed after one repair: 12/12", flush=True)
    else:
        print("photo contract passed first candidate: 12/12", flush=True)
    return code


def self_test():
    fixture = Path(__file__).with_name("granada_photo_positive_fixture.js")
    failures = check(fixture.read_text(encoding="utf-8"))
    if failures:
        raise ValueError("trusted positive control failed: " + ",".join(failures))
    if not check("if (typeof module !== 'undefined') module.exports = {};"):
        raise ValueError("negative control was accepted")
    if check("const = ;") != ["source-syntax"]:
        raise ValueError("syntax diagnostic mismatch")
    if check("throw new Error('test');") != ["commonjs-load"]:
        raise ValueError("load diagnostic mismatch")
    print("Photo verifier preflight: positive 12/12, negative, syntax and load controls passed")


if __name__ == "__main__":
    self_test()
