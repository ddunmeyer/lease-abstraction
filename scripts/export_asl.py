"""Write the synthesized Step Functions definition to statemachine/definition.asl.json (reference copy).

Run after `cdk synth`. CDK (infra/stack.py) is the source of truth; ARNs appear as ${Token} placeholders.
"""
import json
import pathlib

root = pathlib.Path(__file__).resolve().parents[1]
tpl = json.loads((root / "cdk.out" / "LeaseAbstractionStack.template.json").read_text())
sm = next(r for r in tpl["Resources"].values() if r["Type"] == "AWS::StepFunctions::StateMachine")
parts = sm["Properties"]["DefinitionString"]["Fn::Join"][1]
text = "".join(p if isinstance(p, str) else "${" + (p.get("Fn::GetAtt", [p.get("Ref", "?")])[0]) + "}" for p in parts)
out = root / "statemachine" / "definition.asl.json"
out.write_text(json.dumps(json.loads(text), indent=2))
print(f"wrote {out}")
