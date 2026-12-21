# Chatterbox offline2 for Blackwhale RVC 4.0

This is the build recipe for the Chatterbox wheel in the [integrated runtime lock](../runtime-314-chatterbox.lock). It reads the Chinese dictionaries locally and uses SudachiPy 0.7.0 and SudachiDict Core 20261015 for Japanese. Generation and watermarking stay in the upstream implementation.

1. On Windows, use CPython 3.11 as the build interpreter and uv 0.13.12. The inference environment uses Python 3.14.
2. Check out [Resemble AI Chatterbox](https://github.com/resemble-ai/chatterbox/tree/ab55923c27757c90cfcc407baa57dc25a7d25217) at the commit pinned in [the source inventory](chatterbox-git.json). Its [MIT notice](Chatterbox-LICENSE.txt) applies to the upstream code.
3. Put the setuptools 80.10.2 and wheel 0.45.1 wheels in a dedicated tools directory. The builder verifies their hashes. Run the following command in this directory, replacing the arguments with absolute paths and using a new output directory.

    python build.py <checkout> <tools> <uv.exe> <output>

Compare the SHA-256 of the resulting wheel with the offline2 entry in the lock. The [runtime guide](../runtime-314.md) lists the remaining dependencies. Weights, tokenizer dictionaries and voice samples must be prepared separately.
