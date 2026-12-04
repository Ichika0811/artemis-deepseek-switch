#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Live, non-device verification of an artemis-switch target.

Runs inside the target environment (invoked by switch.py verify, which passes
the target's own python). Checks depend on the active mode:

  deepseek: provider enum -> config parse -> credential resolution -> client
            construction -> one real completion against api.deepseek.com
  native:   config parse -> GOOGLE credential presence

The API key is never printed. Requires the target's venv to have the ARTEMIS
dependencies installed (uv sync) and, for the live call, network access.
"""

import argparse
import os
import sys
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="ARTEMIS clone root")
    ap.add_argument("--no-live", action="store_true", help="skip the live completion call")
    args = ap.parse_args()

    root = Path(args.target).resolve()
    sys.path.insert(0, str(root))

    # Load the target's .env BEFORE importing artemis.config: the settings
    # singleton reads it at import time.
    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=root / ".env", override=False)
    except ImportError:
        pass

    mode_file = root / ".artemis-switch" / "mode.txt"
    mode = mode_file.read_text(encoding="utf-8").strip() if mode_file.exists() else ""

    from artemis.config import get_default_llm_config, settings
    from artemis.llm.router import ModelEndpoint, ModelFactory, ModelProvider

    checks = 0

    def ok(label: str) -> None:
        nonlocal checks
        checks += 1
        print(f"OK {checks}: {label}")

    if mode == "deepseek":
        # 1. Provider enum + string mapping
        assert ModelProvider.from_string("deepseek") == ModelProvider.DEEPSEEK
        ok("from_string('deepseek') -> ModelProvider.DEEPSEEK")

        # 2. Active config uses the first-class deepseek provider
        cfg = get_default_llm_config()
        planner = cfg.planner
        assert planner.provider == "deepseek", f"planner provider is {planner.provider!r}"
        ok(f"active config -> {planner.provider}/{planner.model}")

        # 3. Credential resolution (value masked, never printed)
        key = settings.get_api_key("deepseek")
        assert key is not None, "DEEPSEEK_API_KEY not resolved from .env"
        ok(f"DEEPSEEK_API_KEY resolved (len={len(key.get_secret_value())})")

        # 4. Client construction through the first-class branch
        ep = ModelEndpoint(provider=ModelProvider.DEEPSEEK, model_name=planner.model)
        model = ModelFactory.create_model(ep)
        base = getattr(model, "openai_api_base", None) or getattr(
            getattr(model, "root_client", None), "base_url", None
        )
        assert isinstance(base, str) and "deepseek" in base, f"unexpected base_url: {base}"
        ok(f"client -> {type(model).__name__}(base_url={base})")

        # 5. One real completion (bounded: a hanging network must not hang us)
        if not args.no_live:
            import asyncio

            async def one_call() -> str:
                resp = await model.ainvoke(
                    [("human", "Reply with exactly: ARTEMIS-DEEPSEEK-OK")]
                )
                return str(resp.content).strip()

            try:
                out = asyncio.run(asyncio.wait_for(one_call(), timeout=90))
            except TimeoutError:
                print("FAIL: live call timed out after 90s - check the network "
                      "(api.deepseek.com), then retry or use --no-live")
                sys.exit(1)
            # startswith (not "in"): a model that merely quotes the instruction
            # back must NOT pass the check.
            assert out.startswith("ARTEMIS-DEEPSEEK-OK"), f"unexpected reply: {out!r}"
            ok(f"live completion -> {out[:60]!r}")
        else:
            print("SKIP: live call disabled (--no-live)")

        print(f"\nALL {checks} DEEPSEEK CHECKS PASSED")
    elif mode == "native":
        cfg = get_default_llm_config()
        planner = cfg.planner
        assert planner.provider == "google", f"planner provider is {planner.provider!r}"
        ok(f"active config -> {planner.provider}/{planner.model}")
        key = settings.get_api_key("google")
        if key:
            ok(f"GOOGLE key resolved (len={len(key.get_secret_value())})")
        else:
            print("WARN: GOOGLE_API_KEY is empty - native mode will not run tasks")
        print("\nNATIVE MODE CHECKS DONE")
    else:
        print(
            "WARN: no mode set (.artemis-switch/mode.txt missing). "
            "Run 'mode deepseek|native' first; nothing verified."
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
