"""Four arms: prompt B on two providers, each with the frozen #94 guard off and enforcing.

Within a provider the two arms run the identical candidate configuration, task, budgets,
seeds, fixture and observation handling; only the guard mode differs. ``guard-off`` runs
the frozen guard in ``observe`` mode: it records the decisions it would have made and
never acts, so every arm produces the same guard record shape.

Providers:

- ``local``: the #85 configuration ``pydantic-ai-b`` against the local Qwen3.5 9B server,
  exactly as #86 and #94 froze it. Request seeds follow the #86 schedule.
- ``hosted`` (required in preflight and holdout, optional in control): the #93
  configuration ``codex-b`` (``direct`` strategy, the same prompt B and ``messages``)
  through the holdout relay to Pydantic AI ``OpenAICodexModel``. The relay forwards no
  sampling settings and no seed: the Codex path drops temperature, top-p and output
  length and has no seed or top-k.

Every arm shares one host-side cap of ``REQUEST_CAP`` provider requests per journey on
top of the runner's 30 actions and 120 seconds.
"""

from enum import StrEnum

from .paths import AGENT, REPO


class Provider(StrEnum):
    LOCAL = "local"
    HOSTED = "hosted"


class Arm(StrEnum):
    LOCAL_OFF = "local-b-off"
    LOCAL_ENFORCE = "local-b-enforce"
    HOSTED_OFF = "hosted-b-off"
    HOSTED_ENFORCE = "hosted-b-enforce"


ARMS = (Arm.LOCAL_OFF, Arm.LOCAL_ENFORCE, Arm.HOSTED_OFF, Arm.HOSTED_ENFORCE)
LOCAL_ARMS = (Arm.LOCAL_OFF, Arm.LOCAL_ENFORCE)
MODE = {
    Arm.LOCAL_OFF: "observe",
    Arm.LOCAL_ENFORCE: "enforce",
    Arm.HOSTED_OFF: "observe",
    Arm.HOSTED_ENFORCE: "enforce",
}
PROVIDER = {
    Arm.LOCAL_OFF: Provider.LOCAL,
    Arm.LOCAL_ENFORCE: Provider.LOCAL,
    Arm.HOSTED_OFF: Provider.HOSTED,
    Arm.HOSTED_ENFORCE: Provider.HOSTED,
}
OFF = {Provider.LOCAL: Arm.LOCAL_OFF, Provider.HOSTED: Arm.HOSTED_OFF}
ENFORCE = {Provider.LOCAL: Arm.LOCAL_ENFORCE, Provider.HOSTED: Arm.HOSTED_ENFORCE}
CANDIDATE = {
    Provider.LOCAL: AGENT / "configs" / "pydantic-ai-b.json",
    Provider.HOSTED: REPO / "experiments" / "p03-codex" / "configs" / "codex-b.json",
}
CONTROL = AGENT / "configs" / "scripted.json"  # Model-free control, every arm.
REQUEST_CAP = 10  # Provider requests per journey, every arm.
