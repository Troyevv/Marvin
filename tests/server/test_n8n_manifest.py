"""Offline v1 schema and payload boundaries against the installed server package."""

import json
import unittest

from pydantic import ValidationError

from marvin.server.n8n.manifest import Manifest


def closed(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def example():
    return dict(schema_version=1, id="echo_report", revision=1, title=" Эхо ", description="Возвращает метку.",
                effect="read", n8n_workflow_id="exampleEchoWorkflow", n8n_published_version_id="version-1",
                credential_ref="echo_report", webhook_path="marvin/echo_report/v1",
                input_schema=closed({"label": dict(type="string", minLength=1, maxLength=80)}, ["label"]),
                output_schema=closed({"count": dict(type="integer", minimum=0)}, ["count"]))


class ManifestTests(unittest.TestCase):
    def test_normalized_roundtrip_and_snapshot(self):
        raw = example()
        contract = Manifest(**raw)
        raw["input_schema"]["properties"]["label"]["minLength"] = 50
        snapshot = contract.normalized()
        self.assertEqual(snapshot["title"], "Эхо")
        self.assertEqual(snapshot["timeout_ms"], 10_000)
        self.assertEqual(snapshot["input_schema"], example()["input_schema"])
        self.assertEqual(Manifest.model_validate_json(json.dumps(snapshot)).normalized(), snapshot)
        snapshot["input_schema"]["required"].clear()
        self.assertEqual(contract.validate_input({"label": "x"}), {"label": "x"})
        with self.assertRaises(TypeError):
            contract.input_schema.properties["label"] = None
        with self.assertRaises(ValueError):
            contract.validate_input({})
        for timeout in (1000, 30_000):
            self.assertEqual(Manifest(**example(), timeout_ms=timeout).timeout_ms, timeout)

    def test_identity_and_path_are_bound(self):
        for field in example():
            with self.subTest(missing=field), self.assertRaises(ValidationError):
                Manifest(**{k: v for k, v in example().items() if k != field})
        for key, values in {
            "schema_version": [2, True, "1", 1.0], "id": ["", "A", "0a", "a" * 41, "a/b"],
            "revision": [0, -1, True, 1.0], "effect": ["write", None], "title": ["  "],
            "description": [" "], "timeout_ms": [999, 30_001, "1000", True],
            "credential_ref": ["../key", "", "a/b"], "n8n_workflow_id": ["", 42, "../id"],
            "n8n_published_version_id": [None, ""], "token": ["private"],
            "webhook_path": ["https://host/", "/marvin/echo_report/v1", "marvin/echo_report/v2",
                             "marvin/other/v1", "marvin/echo_report%2fv1", "marvin/echo_report/v1?x",
                             "marvin/echo_report/v1#x", "marvin/echo_report/v1/"],
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                    Manifest(**(example() | {key: value}))
        slug = "a" * 40
        valid = example() | dict(id=slug, revision=2, webhook_path=f"marvin/{slug}/v2", effect="change")
        self.assertEqual(Manifest(**valid).effect, "change")

    def test_closed_schema_keywords(self):
        invalid = [
            {"type": "string"}, dict(type="object", properties={}), closed({}) | {"additionalProperties": True},
            closed({}, ["missing"]), closed({"x": {"type": "string"}}, ["x", "x"]),
            closed({}) | {"$ref": "https://untrusted/"}, closed({}) | {"required": None},
        ]
        for child in [
            {"type": "null"}, {"type": "integer", "minimum": 0.5}, {"type": "number", "maximum": float("inf")},
            {"type": "string", "maxLength": -1}, {"type": "number", "minimum": 3, "maximum": 2},
            {"type": "string", "minLength": 4, "maxLength": 3}, {"type": "boolean", "minimum": 1},
            {"type": "string", "pattern": ".*"}, {"type": "string", "enum": ["a", "a"]},
            {"type": "integer", "enum": [True]}, {"type": "integer", "minimum": 1, "enum": [0]},
            {"type": "array", "items": {"type": "number"}}, {"type": "array", "maxItems": 5},
            {"type": "array", "minItems": 3, "maxItems": 2, "items": {"type": "number"}},
            {"type": "integer", "enum": []}, {"type": "object", "properties": {}},
            {"type": "string", "$ref": "#/$defs/hidden"}, {"type": "string", "default": "x"},
        ]:
            invalid.append(closed({"x": child}))
        for schema in invalid:
            with self.subTest(schema=schema), self.assertRaises(ValidationError):
                Manifest(**(example() | {"output_schema": schema}))

    def test_enum_membership_keeps_scalar_types_for_input_and_output(self):
        for kind, choices, good, bad in (
            ("boolean", [True, False], True, [1, 0, 1.0, -0.0]),
            ("integer", [0, 1], 1, [True, False, 1.0, -0.0]),
            ("number", [1], 1, [True, 1.0, "1", float("nan")]),
            ("number", [1.0], 1.0, [True, 1]),
            ("number", [-0.0], 0.0, [False, 0]),
            ("number", [0], 0, [False, -0.0, 0.0]),
        ):
            schema = closed({"x": dict(type=kind, enum=choices)}, ["x"])
            raw = example() | dict(input_schema=schema, output_schema=schema)
            contract = Manifest.model_validate_json(json.dumps(raw))
            for validate, code in ((contract.validate_input, "invalid_argument"),
                                   (contract.validate_output, "workflow_invalid_response")):
                result = validate({"x": good})["x"]
                self.assertIs(type(result), type(good))
                self.assertEqual(result, good)
                for value in bad:
                    with self.subTest(kind=kind, choices=choices, value=value, code=code):
                        with self.assertRaisesRegex(ValueError, f"^{code}$"):
                            validate({"x": value})

    def test_enum_uniqueness_and_schema_types(self):
        for kind, values in (
            ("boolean", [True, True]), ("boolean", [0]), ("integer", [1.0]),
            ("number", [True]), ("number", [1, 1]), ("number", [1.0, 1.0]),
            ("number", [0.0, -0.0]), ("number", [float("nan")]), ("number", [float("inf")]),
        ):
            schema = closed({"x": dict(type=kind, enum=values)})
            with self.subTest(kind=kind, values=values), self.assertRaises(ValidationError):
                Manifest(**(example() | {"input_schema": schema}))
        schema = closed({"x": dict(type="number", enum=[1, 1.0])})
        contract = Manifest(**(example() | {"input_schema": schema}))
        for value in (1, 1.0):
            self.assertIs(type(contract.validate_input({"x": value})["x"]), type(value))

    def test_nested_typed_inputs_and_results(self):
        item = closed({"value": dict(type="number", minimum=-1, maximum=2),
                       "flag": dict(type="boolean"), "mode": dict(type="string", enum=["a", "b"])},
                      ["value", "flag"])
        schema = closed({"items": dict(type="array", minItems=1, maxItems=2, items=item)}, ["items"])
        contract = Manifest(**(example() | dict(input_schema=schema, output_schema=schema)))
        good = {"value": -1, "flag": True, "mode": "a"}
        payload = {"items": [good, {"value": 1.25, "flag": False}]}
        for validate, code in ((contract.validate_input, "invalid_argument"),
                               (contract.validate_output, "workflow_invalid_response")):
            self.assertEqual(validate(payload), payload)
            for bad in [[], [good] * 3, [None], [good | {"flag": 1}], [good | {"value": False}],
                        [good | {"mode": None}], [good | {"mode": "private"}], [good | {"value": "1"}],
                        [good | {"value": 2.01}], [good | {"value": float("nan")}], [good | {"other": 1}]]:
                with self.subTest(items=bad), self.assertRaisesRegex(ValueError, f"^{code}$"):
                    validate({"items": bad})
        basic = Manifest(**example())
        for bad in ({"count": 1.0}, {"count": True}, {"count": -1}, {"count": 1, "other": 0}):
            with self.assertRaisesRegex(ValueError, "^workflow_invalid_response$"):
                basic.validate_output(bad)
        for label in ("", "a" * 81, 1):
            with self.assertRaisesRegex(ValueError, "^invalid_argument$"):
                basic.validate_input({"label": label})

    def test_field_count_and_container_depth(self):
        fields = {str(i): {"type": "boolean"} for i in range(32)}
        schema = closed(fields)
        for _ in range(3):
            schema = closed({"object": schema})
        Manifest(**(example() | {"input_schema": schema}))
        for bad in (closed(fields | {"extra": {"type": "integer"}}),
                    closed({"list": {"type": "array", "maxItems": 1, "items": schema}})):
            with self.assertRaises(ValidationError):
                Manifest(**(example() | {"input_schema": bad}))

    def test_utf8_byte_budgets_include_json_structure(self):
        schema = closed({"x": {"type": "string"}})
        contract = Manifest(**(example() | dict(input_schema=schema, output_schema=schema)))
        for limit, validate in ((16384, contract.validate_input), (32768, contract.validate_output)):
            text = "я" * ((limit - len('{"x":""}')) // 2)
            self.assertEqual(validate({"x": text}), {"x": text})
            with self.assertRaisesRegex(ValueError, "^size_limit$"):
                validate({"x": text + "a"})
