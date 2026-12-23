# ComfyUI For Dummies

A ComfyUI custom node pack that adds a ChatGPT-style interface, accessible via the ComfyUI "Dummies" button in the sidebar.

You describe what you want in plain language; no need to know anything about ComfyUI at all. Your configured AI agent will build the workflow, download AI models, choose every parameter, generate content, inspect for quality, and explain the result.

Turn your ComfyUI into an autonomous end-to-end experience with zero technical knowledge required!

<p align="center">
  <img src="docs/chat.png" width="49%" alt="Chat">
  <img src="docs/home.png" width="49%" alt="Home">
</p>
<p align="center">
  <img src="docs/mobile-chat.png" width="32%" alt="Mobile chat">
  <img src="docs/mobile-menu.png" width="32%" alt="Mobile menu">
</p>

## Install

```
pip install comfyui-for-dummies
comfyui-for-dummies install /path/to/ComfyUI/custom_nodes
```

Install `aiohttp`, `beautifulsoup4` and `Pillow` into ComfyUI's Python environment if they are missing, restart ComfyUI, then open `http://<host>:8188/simple/` and add a model endpoint under Settings.

Alternatively, `git clone` this repository into `ComfyUI/custom_nodes/` and `pip install -r requirements.txt`.

## Features

- Dedicated dark chat UI at `/simple/`: conversation history sidebar, streaming replies, collapsible thinking and tool calls, live workflow progress.
- Attachments (images, video, text files) by button, drag-and-drop or paste. Images and videos are placed in ComfyUI's `input/` folder so workflows can load them.
- The LLM can create, edit and run workflows, and decides which workflow to run and all of its parameters.
- Tools: `list_workflows`, `read_workflow`, `save_workflow`, `edit_workflow`, `run_workflow`, `search_nodes`, `get_node_info`, `list_models`, `search_templates`, `search_comfy_hub`, `list_files`, `read_file`, `view_image`, `view_video`, `crop_image`, `resize_image`, `rotate_image`, `pad_image`, `join_images`, `convert_image`, `split_video`, `trim_video`, `join_videos`, `extract_video_frame`, `set_video_audio`, `trim_audio`, `split_audio`, `join_audio`, `mix_audio`, `adjust_audio`, `convert_audio`, `display_result`, `fetch_url`, `download_url`, `web_search` (DuckDuckGo), `web_image_search`, `web_reverse_image_search` (TinEye), `huggingface_search`, `huggingface_files`, `huggingface_download`, `add_memory`, `edit_memory`, `remove_memory`, `list_memories`, `search_memories`, `get_memory`, `delete_model` and `delete_workflow` (off by default).
- The assistant is told the machine's GPU and memory (VRAM, unified/shared memory, system RAM) at the start of each chat, using ComfyUI's own memory accounting plus any loaded hardware-monitor node, so it can pick models that fit.
- Library views in the sidebar (images, videos, audio, 3D, other) browse everything ComfyUI has generated.
- Memories: the assistant can save short notes (lessons learned, your preferences) that are included in every chat. Manage or disable them under Settings → Memories. **Automatically review chat for memories** is on by default: after a period of chat inactivity (60 seconds by default, configurable) a reviewer model, given only the memory tools and your existing memories, saves new lessons and preferences. Choose its model, idle delay and timeout there.
- Responsive layout: works on phones, with a slide-out sidebar, an expanding input and double-tap zoom on images.
- Any endpoint speaking OpenAI Chat Completions, OpenAI Responses or Anthropic Messages.
- The ComfyUI editor gets a light-blue "Dummies" button.

## Security settings

Settings → Security shows what the assistant may do: downloading models from Hugging Face (on), downloading content from URLs (on), deleting models (off), deleting workflows (off), and web search (on). Memories can be turned off separately. Disabled tools are hidden from the model and refused if called. An optional Hugging Face token enables faster download speeds and access to your private repositories.

These switches are **read-only in the web page by default**, so nobody who can reach ComfyUI can widen the assistant's powers. The operator changes them by editing `user/for-dummies/settings.json` and restarting ComfyUI, or by starting ComfyUI with the environment variable `DUMMIES_GUI_ALLOW_SECURITY_CHANGES=1` (also `true`/`yes`/`on`), which lets the Settings page edit them. Leave it unset unless you trust everyone who can open the ComfyUI URL.

## Deploying from source

`./deploy.sh <host> --restart` rsyncs to a remote ComfyUI and restarts its `comfyui.service` user unit.

## Notes

- Data (settings, conversations, attachments) lives in `ComfyUI/user/for-dummies/`. API keys are stored in `settings.json` (mode 0600) and never sent back to the browser.
- Workflows created by the assistant are stored in API format there and exported to `user/default/workflows/ForDummies/` so they open in the editor.
- `view_video` and the video editing tools (`split_video`, `trim_video`, `join_videos`, `extract_video_frame`, `set_video_audio`) and the audio editing tools (`trim_audio`, `split_audio`, `join_audio`, `mix_audio`, `adjust_audio`, `convert_audio`) need `ffmpeg`/`ffprobe`. `view_video` uses them to sample frames. Native video input is used when the LLM endpoint is marked as supporting it; otherwise frames are sampled.

## Testing

`python tests/<name>_test.py` runs one offline suite (no ComfyUI or model needed). `tests/latent_bugs_test.py` runs every script in `tests/regressions/`, one per fixed bug; its browser scripts need Playwright: `uv run --with aiohttp --with beautifulsoup4 --with pillow --with playwright python tests/latent_bugs_test.py`.

Set `E2E_LLM_BASE_URL` to an OpenAI-compatible endpoint if none is configured yet, then:

`python tests/e2e.py <comfy_base_url> "<prompt>" [attachments...]` drives a live conversation and prints the tool trace.

## Screenshots

`docs/*.png` are generated from synthetic data (a throwaway database and generated placeholder images, never a live instance). After styling changes, regenerate them:

```
uv run --with aiohttp --with pillow --with beautifulsoup4 --with playwright tools/screenshots.py
```

Set `CHROMIUM=/path/to/chrome` if Playwright's browser is not installed (`playwright install chromium`).
