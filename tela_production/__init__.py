"""H3 script application to one Tela production plan."""
from .application import Production, compile_application
from .checks import validate_plan
from .segments import validate_for_segments

ASSET_COLLECTION_TYPE = "MIE_TELA_ASSET_COLLECTION_V1"


def validate_for_tela(plan, object_info):
    """Fail closed on older *running* Tela nodes, including a stale ComfyUI process."""
    optional = object_info.get("MieTelaLoopFirstPass", {}).get("input", {}).get("optional", {})
    if "plan_json_input" not in optional:
        raise ValueError("Tela 缺少 plan_json_input，请升级 Tela 并重启对应的 ComfyUI。")
    slot = optional.get("asset_collection")
    supports = isinstance(slot, (list, tuple)) and slot and slot[0] == ASSET_COLLECTION_TYPE
    validate_plan(plan, capabilities={"references"} if supports else set())


__all__ = ["ASSET_COLLECTION_TYPE", "Production", "compile_application", "validate_plan",
           "validate_for_tela", "validate_for_segments"]
