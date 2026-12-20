import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec("onnx"), "ONNX export tools required")
class ExportShapeTests(unittest.TestCase):
    def test_reshape_changes_only_constant_nonzero_shapes(self):
        from onnx import TensorProto, helper
        from infer.modules.onnx.export_compat import normalize_constant_reshapes

        def tensor(name, dims):
            return helper.make_tensor(name, TensorProto.INT64, [len(dims)], dims)

        def reshape(name, domain=""):
            return helper.make_node("Reshape", ["x", name], [name + "_out"],
                                    name=name, domain=domain, allowzero=1)

        nodes = [reshape(k) for k in ("fixed", "literal_zero", "dynamic", "override")]
        nodes += [reshape("private", "custom")]
        inputs = [helper.make_tensor_value_info("x", TensorProto.FLOAT, [1, 4])]
        for k in ("override", "dynamic"):
            inputs.append(helper.make_tensor_value_info(k, TensorProto.INT64, [2]))
        constants = [tensor("fixed", [2, -1]), tensor("literal_zero", [0, 2]),
                     tensor("override", [4, 1]), tensor("private", [4, 1])]
        graph = helper.make_graph(nodes, "test", inputs, [], initializer=constants)
        model = helper.make_model(graph)
        self.assertEqual(normalize_constant_reshapes(model), ["fixed"])
        self.assertEqual([n.attribute[0].i for n in model.graph.node], [0, 1, 1, 1, 1])
        self.assertEqual(normalize_constant_reshapes(model), [])

    def test_omit_only_explicit_zero_output_padding(self):
        from onnx import helper
        from infer.modules.onnx.export_compat import omit_default_output_padding

        nodes = [helper.make_node("ConvTranspose", ["x", "w"], [key], name=key, domain=domain,
                                  output_padding=padding, strides=[2], pads=[1, 1])
                 for key, domain, padding in (("zero", "", [0]), ("one", "", [1]),
                                              ("vendor", "custom", [0]))]
        model = helper.make_model(helper.make_graph(nodes, "test", [], []))
        self.assertEqual(omit_default_output_padding(model), ["zero"])
        self.assertEqual(omit_default_output_padding(model), [])
        self.assertEqual({a.name for a in model.graph.node[0].attribute}, {"strides", "pads"})
        for node in model.graph.node[1:]:
            self.assertIn("output_padding", [a.name for a in node.attribute])


if __name__ == "__main__":
    unittest.main()
