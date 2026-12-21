Speech synthesis and tokenization

The file paths below refer to the bundled speech runtime, when installed.
License filenames without a directory are relative to this file.
Package origins and local changes are listed in ../chatterbox/sources.json.
See ../chatterbox/model-snapshot.json for model files.

Chatterbox
----------
The following credits cover portions of chatterbox/models.

voice_encoder/voice_encoder.py
    Real-Time-Voice-Cloning.LICENSE.txt
s3gen/utils/mel.py
    Matcha-TTS.LICENSE.txt
s3gen/matcha/text_encoder.py
    Glow-TTS.LICENSE.txt
s3gen/xvector.py
    FunASR.LICENSE.txt
s3gen/transformer/activation.py and s3gen/hifigan.py
    BigVGAN.LICENSE.txt
    snake.LICENSE.txt
s3gen/hifigan.py
    ParallelWaveGAN.LICENSE.txt
    The HiFi-GAN license is reproduced in COPYRIGHT-NOTICE.txt at the app root.

The Apache License 2.0 applies to the files marked with that license in
s3gen, including adaptations from CosyVoice. Their original author and
modification notices are retained in the source files.
https://github.com/FunAudioLLM/CosyVoice

S3Tokenizer and Perth
---------------------
S3Tokenizer includes code adapted from OpenAI Whisper.
    whisper.LICENSE.txt
The Apache License 2.0 also covers S3Tokenizer code as indicated in the
original files, and timm padding helpers in Perth's
perth_net/perth_net_implicit/utils.py.
    Copyright 2020 Ross Wightman
    https://github.com/huggingface/pytorch-image-models/blob/01a0e25a67305b94ea767083f4113ff002e4435c/timm/models/layers/padding.py

For the Apache License 2.0 text, see ../chatterbox/s3tokenizer/LICENSE.
For Perth's own license, see ../chatterbox/resemble-perth/LICENSE.

Chinese tokenizer
-----------------
The spaCy model notice applies to features.msgpack and weights.npz in
assets/chatterbox/spacy_ontonotes. The source list describes the upstream
model. This package does not include the OntoNotes training corpus.
    spacy/LICENSE
    spacy/LICENSES_SOURCES
    https://huggingface.co/spacy/zh_core_web_sm/tree/1868f266e2b6f4aab8ff1c30addcca5f53597a3e/tokenizer/pkuseg_model
See ../chatterbox/spacy-pkuseg/LICENSE for the separate software license
and ../chatterbox/spacy-ontonotes.json for the origin and file hashes.

srsly
-----
The bundled copy of ruamel.yaml 0.16.7 is covered by ruamel.yaml.LICENSE.txt.
srsly/msgpack/_msgpack_numpy.py carries the original notice
    Copyright (c) 2013-2018, Lev E. Givon
    All rights reserved.
The upstream BSD text is included in msgpack-numpy.LICENSE.md.
For msgpack-python, see the shared notice in
runtime/Lib/site-packages/msgpack-1.2.4.dist-info/licenses/COPYING.
