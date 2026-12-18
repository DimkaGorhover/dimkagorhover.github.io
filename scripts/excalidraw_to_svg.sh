#!/usr/bin/env bash
# Export a .excalidraw file as a standalone SVG with embedded fonts and a white background.
# Usage: scripts/excalidraw_to_svg.sh diagram.excalidraw > diagram.excalidraw.svg
# Needs agent-browser, python3 and internet access (the library comes from esm.sh).
set -euo pipefail

input=${1:?usage: excalidraw_to_svg.sh diagram.excalidraw > diagram.excalidraw.svg}
session="excalidraw-$$"
page="$(mktemp -d)/export.html"
trap 'agent-browser --session "$session" close > /dev/null 2>&1; rm -rf "$(dirname "$page")"' EXIT

# Pinned: 0.18.1 hangs while loading from esm.sh (December 2026).
cat > "$page" << 'HTML'
<!DOCTYPE html><meta charset="utf-8">
<script type="module">
  import { exportToSvg } from "https://esm.sh/@excalidraw/excalidraw@0.18.0?bundle";
  // XMLSerializer, not outerHTML: that one writes &nbsp;, which is not valid in an SVG file.
  window.toSvg = async ({ elements, appState, files }) => new XMLSerializer().serializeToString(await exportToSvg({
    elements: elements.filter(e => !e.isDeleted),
    appState: { ...appState, viewBackgroundColor: "#ffffff", exportBackground: true, exportWithDarkMode: false },
    files: files || {},
  }));
</script>
HTML

agent-browser --session "$session" open "file://$page" > /dev/null
agent-browser --session "$session" wait --fn "window.toSvg !== undefined" > /dev/null
{ printf 'toSvg('; cat "$input"; printf ')'; } \
  | agent-browser --session "$session" eval --stdin --json \
  | python3 -c '
import json, sys
reply = json.load(sys.stdin)
if not reply["success"]:
    sys.exit("export failed: " + str(reply["error"]))
print(reply["data"]["result"])'
