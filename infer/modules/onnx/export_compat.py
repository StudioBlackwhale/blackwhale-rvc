"""Simplify equivalent ONNX attributes for portable inference graphs."""


def normalize_constant_reshapes(model):
    """Leave runtime-dependent shapes and literal zeros untouched.

    Both allowzero settings have identical semantics for nonzero constant
    target shapes. Use the default for wider compatibility. Initializers that
    the caller can override through a graph input are not constants.
    """
    import onnx
    from onnx import numpy_helper

    inputs = {value.name for value in model.graph.input}
    initializers = {v.name: v for v in model.graph.initializer if v.name not in inputs}
    changed = []
    for node in model.graph.node:
        if node.domain not in ("", "ai.onnx") or node.op_type != "Reshape":
            continue
        shape = initializers.get(node.input[1])
        if shape is None or shape.data_type != onnx.TensorProto.INT64 or len(shape.dims) != 1:
            continue
        if (numpy_helper.to_array(shape) == 0).any():
            continue
        for attr in node.attribute:
            if attr.name == "allowzero" and attr.i == 1:
                attr.i = 0
                changed.append(node.name)
    return changed


def omit_default_output_padding(model):
    """Omit explicit zeros when ConvTranspose uses the ONNX default."""
    changed = []
    for node in model.graph.node:
        if node.op_type != "ConvTranspose" or node.domain not in ("", "ai.onnx"):
            continue
        for i, attr in enumerate(node.attribute):
            if attr.name == "output_padding" and len(attr.ints) and not any(attr.ints):
                del node.attribute[i]
                changed.append(node.name)
                break
    return changed
