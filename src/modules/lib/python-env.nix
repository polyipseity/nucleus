# modules/lib/python-env.nix - one Python environment for every managed tool
# that parses YAML, validates JSON Schema, scores prose, or drives CamillaDSP.
#
# WHY: declared once instead of six withPackages calls, each of which guessed a
# different subset (five said pyyaml only, one added websockets). The YAML
# consumers (litellm-aliases.py, harness-model-drift.py, merge-harness-models.py,
# camilladsp-heartbeat.py, the test preflight) and the lint consumers
# (jsonschema, nltk, textstat in writing_lint) now share one closure, so a
# missing package cannot fail at runtime inside a step.
#
# WHY one env and not several: this closure is 1421 MB against 1364 MB for the
# base interpreter, so the whole dependency set costs 57 MB, about 4%, on a
# closure every consumer already pulls.
{ pkgs }:
pkgs.python3.withPackages (p: [
  p.jsonschema
  p.nltk
  p.pyyaml
  p.textstat
  p.websockets
])
