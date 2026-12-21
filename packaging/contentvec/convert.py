"""Rebuild the Blackwhale HuBERT bundle from the upstream ContentVec legacy 500 file.

Uses public project metadata and local, digest-pinned model data. It does not
load any pickle object or run model code. Use a new destination directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import pickletools
import re
from tempfile import TemporaryDirectory
import zipfile

SOURCE = '60d936ec5a566776fc392e69ad8b630d14eb588111233fe313436e200a7b187b'
EXPECTED = {
    'config.json': '0346950779dfb7f9316fa74ed846e2b8a22a08eedfdc5387b73f327cb1a4a7cf',
    'preprocessor_config.json': '7c1976a680fb7acc757cd36fb08eef878fa36c70b4c9d2d595df9c608bbbbf0e',
    'model.safetensors': '56383d2a4e01aca13aedb47252870e98d3a0e5d1d7161a9e2f2eb1a4e58a04a3',
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def transformer_key(name):
    if name == 'mask_emb':
        return 'masked_spec_embed'
    if name.startswith('layer_norm.'):
        return 'feature_projection.' + name
    name = re.sub(r'^feature_extractor\.conv_layers\.(\d+)\.0\.',
                  r'feature_extractor.conv_layers.\1.conv.', name)
    for old, new in [
        ('conv_layers.0.2.', 'conv_layers.0.layer_norm.'),
        ('post_extract_proj.', 'feature_projection.projection.'),
        ('encoder.pos_conv.0.', 'encoder.pos_conv_embed.conv.'),
        ('weight_g', 'parametrizations.weight.original0'),
        ('weight_v', 'parametrizations.weight.original1'),
        ('self_attn_layer_norm.', 'layer_norm.'),
        ('self_attn.', 'attention.'),
        ('.fc1.', '.feed_forward.intermediate_dense.'),
        ('.fc2.', '.feed_forward.output_dense.'),
    ]:
        name = name.replace(old, new)
    return name


def fields(ops):
    # The verified archive places primitive model and task field values
    # just after each BINUNICODE and its memo index.
    i = ops.index(('BINUNICODE', 'label_rate'))
    j = ops.index(('BINUNICODE', 'enable_padding'), i)
    result = {}
    for pos in range(i, j):
        code, key = ops[pos]
        if code != 'BINUNICODE' or ops[pos + 1][0] not in ('BINPUT', 'LONG_BINPUT'):
            continue
        kind, value = ops[pos + 2]
        if kind in ('NEWTRUE', 'NEWFALSE'):
            value = kind == 'NEWTRUE'
        elif kind not in ('BININT1', 'BININT2', 'BININT', 'BINUNICODE', 'BINFLOAT'):
            continue
        result[key] = value
    return result


def configs(ops):
    from transformers import HubertConfig, Wav2Vec2FeatureExtractor, __version__
    require(__version__ == '4.49.0', 'Use Transformers 4.49.0 for serialization')
    info = fields(ops)
    require(info['conv_feature_layers'] ==
            '[(512,10,5)] + [(512,3,2)] * 4 + [(512,2,2)] * 2',
            'Convolutional feature layout')
    require(info['extractor_mode'] == 'default', 'Expected group normalization')
    require(info['sample_rate'] == 16000 and info['normalize'] is False, 'Sample format')
    config = HubertConfig(
        architectures=['HubertModelWithFinalProj'], torch_dtype='float16',
        hidden_size=info['encoder_embed_dim'], num_hidden_layers=info['encoder_layers'],
        num_attention_heads=info['encoder_attention_heads'],
        intermediate_size=info['encoder_ffn_embed_dim'], hidden_act=info['activation_fn'],
        conv_dim=[512] * 7, conv_kernel=[10] + [3] * 4 + [2] * 2, conv_stride=[5] + [2] * 6,
        conv_bias=info['conv_bias'], num_conv_pos_embeddings=info['conv_pos'],
        num_conv_pos_embedding_groups=info['conv_pos_groups'], feat_extract_norm='group',
        feat_proj_dropout=info['dropout_input'], attention_dropout=info['attention_dropout'],
        activation_dropout=info['activation_dropout'], hidden_dropout=info['dropout'],
        layerdrop=info['encoder_layerdrop'], mask_time_length=info['mask_length'],
        mask_time_prob=info['mask_prob'], mask_feature_prob=info['mask_channel_prob'],
        mask_feature_length=info['mask_channel_length'],
        do_stable_layer_norm=info['layer_norm_first'], classifier_proj_size=info['final_dim'],
    )
    processor = Wav2Vec2FeatureExtractor(sampling_rate=info['sample_rate'],
                                        do_normalize=info['normalize'])
    return {name: obj.to_json_string().replace('\n', '\r\n').encode('utf-8')
            for name, obj in [('config.json', config), ('preprocessor_config.json', processor)]}


def records(ops):
    # Specific grammar of the pinned data.pkl. All tags, including GLOBAL and
    # REDUCE, are read as plain metadata. No pickle object is ever loaded.
    first = ops.index(('BINUNICODE', 'mask_emb')) - 8
    require(ops[first] == ('BINUNICODE', 'model') and
            ops[first + 2] == ('GLOBAL', 'collections OrderedDict') and
            ops[first + 7][0] == 'MARK', 'Tensor table header')
    memo, tokens = {}, []
    for op, arg in ops[first:ops.index(('SETITEMS', None), first)]:
        if op in ('LONG_BINPUT', 'BINPUT'):
            require(arg not in memo, 'Unexpected memo entry')
            memo[arg] = tokens[-1]
        elif op in ('LONG_BINGET', 'BINGET'):
            tokens.append(memo[arg])
        else:
            tokens.append((op, arg))
    iterator = iter(tokens[5:])

    def read(tag, expect=None):
        op, arg = next(iterator)
        require(op in tag.split() and (expect is None or arg == expect), 'Tensor record ' + tag)
        return arg

    def integer():
        return read('BININT BININT1 BININT2')

    def dims():
        values = []
        for op, arg in iterator:
            if op.startswith('TUPLE'):
                require(1 <= len(values) <= 3 and op == 'TUPLE' + str(len(values)), 'Tensor rank')
                return values
            require(op in ('BININT', 'BININT1', 'BININT2'), 'Tensor dimension')
            values.append(arg)
        raise ValueError('Incomplete dimensions')

    for index in range(214):
        name = read('BINUNICODE')
        read('GLOBAL', 'torch._utils _rebuild_tensor_v2')
        read('MARK')
        read('MARK')
        read('BINUNICODE', 'storage')
        read('GLOBAL', 'torch FloatStorage')
        read('BINUNICODE', str(index))
        read('BINUNICODE', 'cpu')
        count = integer()
        read('TUPLE')
        read('BINPERSID')
        require(integer() == 0, 'Storage offset')
        shape, stride = dims(), dims()
        require(count == math.prod(shape) and stride == [
            math.prod(shape[n + 1:]) for n in range(len(shape))], name)
        read('NEWFALSE')
        read('GLOBAL', 'collections OrderedDict')
        read('EMPTY_TUPLE')
        read('REDUCE')
        read('TUPLE')
        read('REDUCE')
        yield name, index, shape
    require(next(iterator, None) is None, 'Unexpected extra tensor')


def convert(source, folder):
    import numpy as np
    require(not folder.exists(), 'Provide a new output directory')
    with source.open('rb') as handle:
        require(hashlib.file_digest(handle, 'sha256').hexdigest() == SOURCE,
                'Unexpected checkpoint SHA-256')
        handle.seek(0)
        with zipfile.ZipFile(handle) as z:
            ops = [(o.name, a) for o, a, _ in pickletools.genops(z.read('archive/data.pkl'))]
            settings = configs(ops)
            mapping = {}
            for name, index, shape in records(ops):
                if name == 'label_embs_concat':
                    require(index == 1 and shape == [504, 256], 'Training dictionary')
                    continue
                key = transformer_key(name)
                require(key not in mapping, 'Duplicate output key')
                mapping[key] = (index, shape)
            require(len(mapping) == 213, 'Inference tensor count')
            header = {'__metadata__': {'format': 'pt'}}
            size = 0
            for key, (_, shape) in sorted(mapping.items()):
                end = size + math.prod(shape) * 2
                header[key] = dict(dtype='F16', shape=shape, data_offsets=[size, end])
                size = end
            raw = json.dumps(header, separators=(',', ':')).encode('utf-8')
            raw += b' ' * (-len(raw) % 8)
            folder.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=folder.parent) as scratch:
                tmp = Path(scratch) / 'hubert_base'
                tmp.mkdir()
                for name, data in settings.items():
                    (tmp / name).write_bytes(data)
                with (tmp / 'model.safetensors').open('xb') as out:
                    out.write(len(raw).to_bytes(8, 'little'))
                    out.write(raw)
                    for key, (index, shape) in sorted(mapping.items()):
                        fp32 = np.frombuffer(z.read(f'archive/data/{index}'), dtype='<f4')
                        require(fp32.size == math.prod(shape), key + ' storage size')
                        fp16 = fp32.astype('<f2')
                        require(fp16.astype('<f4').tobytes() == fp32.tobytes(), key + ' precision')
                        out.write(fp16.tobytes())
                for name, expected in EXPECTED.items():
                    actual = digest(tmp / name)
                    require(actual == expected, f'{name} SHA-256 {actual}')
                tmp.rename(folder)
    return len(mapping)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      USE_TORCH='0', USE_TF='0', USE_FLAX='0')
    print(json.dumps(dict(inference_tensors=convert(args.checkpoint, args.destination),
                          source_sha256=SOURCE, output_sha256=EXPECTED), indent=2))


if __name__ == '__main__':
    main()
