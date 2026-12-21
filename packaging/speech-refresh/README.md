# Reproducing the speech wheels

Use CPython 3.11 for Windows x64 and uv 0.13.12. The application itself uses Python 3.14. This build uses no speech model or network access.

1. Obtain the [pinned Chatterbox checkout](https://github.com/resemble-ai/chatterbox/tree/ab55923c27757c90cfcc407baa57dc25a7d25217). [The input inventory](../chatterbox-offline/chatterbox-git.json) records the original source hashes.
2. Put the three files in [build-inputs.json](build-inputs.json) in an empty tools folder. Each record provides a URL and SHA-256 digest.
3. From this folder run the following command with your local paths and a new output directory.

    python -I -B rebuild.py <checkout> <tools> <uv.exe> <output>

The private build first makes the offline2 and inference wheels, validates the input hashes, and incorporates [the independent segment merger](merge.py) and final dependency pin. The final output contains the two inference wheels, the build record and the updated speech notice inventory. The hashes of the resulting wheels must match the full [integrated lock](../runtime-314-chatterbox.lock). Build inputs and intermediate wheel files stay outside the release. Changes to the code, toolchain or dependency versions require a new hash review.

