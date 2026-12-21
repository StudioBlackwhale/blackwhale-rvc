# ContentVec legacy 500 for the RVC HuBERT loader

This tool uses the original ContentVec authors' [pretrained model](https://github.com/auspicious3000/contentvec/blob/d746688a32940f4bee410ed7c87ec9cf8ff04f74/README.md#pre-trained-models) and [MIT license](https://github.com/auspicious3000/contentvec/blob/d746688a32940f4bee410ed7c87ec9cf8ff04f74/LICENSE). The repository owner [confirmed that the pretrained model is also MIT licensed](https://github.com/auspicious3000/contentvec/issues/34#issuecomment-2734972616). Keep licenses/models/ContentVec.txt with the model and retain the complete MIT grant.

## Reproduction

1. Obtain checkpoint_best_legacy_500.pt directly via the [IBM Box link](https://ibm.box.com/s/z1wgl1stco8ffooyatzdwsqn2psd9lrr) under ContentVec_legacy, 500 classes. Size 1,330,114,945 bytes. SHA-256 60d936ec5a566776fc392e69ad8b630d14eb588111233fe313436e200a7b187b.
2. Use the following commands from this folder in Windows PowerShell, with the checkpoint in the current directory and a **new** output folder. Use a separate Python 3.11 x64 tool environment outside the client. Build tools are pinned for serialization only. The packaged inference runtime uses its own dependencies.

~~~powershell
py -3.11 -m venv .build
.\.build\Scripts\python.exe -I -B -m pip install --require-hashes --only-binary=:all: -r build-requirements.txt
.\.build\Scripts\python.exe -I -B .\convert.py .\checkpoint_best_legacy_500.pt .\output\hubert_base
~~~

3. On success, place the three files from output/hubert_base in assets/hubert/hubert_base of the build stage. Keep the 1.33 GB upstream source, tool environment, and test output outside the client. No model or package downloads occur during inference. The importer rejects a mismatched input digest and an existing output folder.

## Changes

The converter checks the pinned archive before parsing its fixed metadata grammar. It uses Python's pickletools as a disassembler. It never imports the referenced functions, unpickles objects or loads the checkpoint with torch. It omits the training dictionary label_embs_concat and retains the 213 inference tensors. It verifies the exact FP32 bytes after round-tripping every value through FP16. It maps Fairseq names to Transformers names and serializes ordered FP16 blocks in the safetensors format. The projection for v1 remains present. HuBERT and 16 kHz single-channel feature extractor configurations come from the upstream checkpoint fields, the RVC architecture and Transformers 4.49.0 defaults. JSON line endings are CRLF for byte-for-byte compatibility. The script checks all three output hashes internally.

The loader checks the same digests in infer/lib/hubert.py. Updating any upstream input or output requires revalidating provenance, configuration, precision and both RVC feature paths.
