"""Prompt templates and VLM message formatting adapter for HMR-USV Role14.

Supports role-specialized models (Proposed_S/R/T) and monolithic baselines
(B_mixed without role prompt, C_mixed_instruction with role instruction).
Only verified local observations and causally delivered non-GT messages enter prompts.
"""
import base64
import io
import json
from pathlib import Path
from PIL import Image
from hmr_storage import paths
from role14_access import encode, get_inference_input, RULE
from role14_loader import Release
from stage2_qa import check

ROLE_SYSTEM_PROMPTS = {
    "environment_search": (
        "You are an autonomous USV assigned the environment_search (S) role. "
        "Perception boundary: local onboard RGB frames, noisy GPS/IMU, and authorized peer messages. "
        "Cognitive boundary: estimate coverage ratio, blind quadrants, next search quadrant, and candidate discovery events. "
        "Communication contract: emit only PEER_STATUS, SEARCH_REGION_SUMMARY, CANDIDATE_DISCOVERED, or RECOGNITION_REQUEST. "
        "Do NOT classify vessel subtypes or track identities across occluded windows. "
        "Respond with a single valid JSON object only."
    ),
    "target_recognition": (
        "You are an autonomous USV assigned the target_recognition (R) role. "
        "Perception boundary: local onboard full-frame RGB, noisy GPS/IMU, and authorized peer messages. "
        "Cognitive boundary: verify vessels, recognize visual categories, viewing aspect, distance band, and abstain/reject on empty or insufficient evidence. "
        "Communication contract: emit only PEER_STATUS, RECOGNITION_RESPONSE, TARGET_CONFIRMED, TARGET_REJECTED, TRACKING_REQUEST, HANDOFF_REQUEST, HANDOFF_ACK, or HANDOFF_FAILED. "
        "Do NOT estimate region coverage grids or predict future trajectories. "
        "Respond with a single valid JSON object only."
    ),
    "target_tracking": (
        "You are an autonomous USV assigned the target_tracking (T) role. "
        "Perception boundary: local onboard temporal RGB sequence, noisy GPS/IMU, and authorized peer messages. "
        "Cognitive boundary: assess visibility continuity, occlusion transitions, target loss/reacquisition, motion trend, speed band, and 1 s displacement forecast. "
        "Communication contract: emit only PEER_STATUS, TRACKING_UPDATE, TRACKING_LOST, REACQUISITION_REQUEST, HANDOFF_REQUEST, HANDOFF_ACK, HANDOFF_FAILED, or RESEARCH_REQUEST. "
        "Do NOT output region coverage grids or fine-grained vessel classification. "
        "Respond with a single valid JSON object only."
    ),
}

UNIFIED_NO_ROLE_PROMPT = (
    "You are a maritime USV vision-language assistant. Analyze the provided onboard RGB frame(s), "
    "noisy GPS/IMU measurements, and causally received peer messages to fulfill the requested task. "
    "Respond with a single valid JSON object only."
)

UNIFIED_WITH_ROLE_PROMPT = (
    "You are a multi-role maritime USV vision-language assistant. Strictly follow the specified role "
    "boundary, task instruction, and communication contract. Use only the provided local observations "
    "and causally received peer messages. Respond with a single valid JSON object only."
)

TASK_INSTRUCTIONS = {
    "region_assessment": (
        "Assess the assigned search region coverage and candidate discovery status. "
        "Return JSON with keys: task, coverage_ratio, repeated_coverage_ratio, visible_count, "
        "occupied_sectors, blind_quadrants, next_search_quadrant, discovery_events, "
        "should_request_recognition, recommended_action."
    ),
    "blind_region_assessment": (
        "Assess quadrant-level coverage and identify blind regions to prioritize next. "
        "Return JSON with keys: task, quadrant_coverage, blind_quadrants, next_search_quadrant, coverage_ratio."
    ),
    "candidate_discovery": (
        "Evaluate candidate discovery or reacquisition trigger using local observations and any received messages. "
        "Return JSON with keys: task, has_new_candidate, has_reacquisition_request, candidate_sectors, "
        "distance_band, dispatch_message."
    ),
    "vessel_classification": (
        "Identify visible vessels ordered left-to-right by horizontal center. Mark insufficient-evidence targets as 'abstain'. "
        "Return JSON with keys: task, target_count, detections, categories, has_insufficient_evidence, should_request_tracking."
    ),
    "hard_negative_rejection": (
        "Verify whether any valid vessel target is present in this frame and reject empty/negative observations. "
        "Return JSON with keys: task, has_target, decision, categories, should_request_tracking."
    ),
    "insufficient_evidence_rejection": (
        "Assess observation quality for visible targets and decide whether to abstain or cautiously confirm. "
        "Return JSON with keys: task, decision, abstain_count, difficult_count, clear_count, reasons."
    ),
    "candidate_verification": (
        "Respond to incoming candidate discovery / recognition requests using the current local RGB frame. "
        "Return JSON with keys: task, incoming_request_types, verified_target_count, verified_categories, "
        "verification_decision, dispatch_message."
    ),
    "motion_understanding": (
        "Analyze the ordered 5-frame sequence to describe per-target continuity, motion trend, speed band, and 1 s forecast. "
        "Return JSON with keys: task, visible_at_end, tracked_objects, has_occlusion_event, has_target_loss, recommended_action."
    ),
    "occlusion_reasoning": (
        "Analyze visibility transitions, partial/full occlusions, losses, and reacquisitions across the frame sequence. "
        "Return JSON with keys: task, occlusion_events_count, reacquired_count, lost_count, occlusion_summary, trigger_reacquisition."
    ),
    "cross_usv_handoff": (
        "Decide whether to accept or reject incoming handoff/tracking requests based on the local temporal observation. "
        "Return JSON with keys: task, incoming_request_types, visible_at_end, handoff_decision, continuity_established."
    ),
    "sensor_availability": (
        "Confirm local GPS and IMU sensor availability. Return JSON with keys: gps, imu."
    ),
    "peer_freshness": (
        "Compute the age in nanoseconds of each delivered PEER_STATUS message relative to the decision timestamp. "
        "Return JSON with key: age_ns."
    ),
}


def _convert_image(raw_bytes: bytes, image_format: str):
    if image_format == "bytes":
        return raw_bytes
    if image_format == "pil":
        with Image.open(io.BytesIO(raw_bytes)) as im:
            return im.convert("RGB").copy()
    if image_format == "base64":
        encoded = base64.b64encode(raw_bytes).decode("ascii")
        return f"data:image/png;base64,{encoded}"
    raise ValueError(f"Unsupported image_format: {image_format}")


def format_vlm_messages(
    inputs: dict,
    *,
    role_id=None,
    mode: str = "role_specialized",
    image_format: str = "pil",
    answer=None,
):
    """Build chat-style multimodal messages from verified get_inference_input() output."""
    check(mode in ("role_specialized", "mixed_no_role", "mixed_with_role"), f"Invalid mode: {mode}")
    check(image_format in ("bytes", "pil", "base64"), f"Invalid image_format: {image_format}")
    if role_id is not None:
        check(role_id in RULE, f"Unknown role_id: {role_id}")

    if mode == "role_specialized":
        check(role_id in RULE, "role_specialized mode requires a valid role_id")
        system_prompt = ROLE_SYSTEM_PROMPTS[role_id]
    elif mode == "mixed_with_role":
        check(role_id in RULE, "mixed_with_role mode requires a valid role_id")
        system_prompt = f"{UNIFIED_WITH_ROLE_PROMPT} Active role: {role_id}."
    else:
        system_prompt = UNIFIED_NO_ROLE_PROMPT

    task = inputs.get("instruction", "")
    task_guide = TASK_INSTRUCTIONS.get(task, f"Complete task '{task}' and return a single valid JSON object.")
    obs_payload = {k: v for k, v in inputs.items() if k != "images"}
    user_text = f"Task: {task}\n{task_guide}\nObservation:\n{encode(obs_payload)}"

    user_content = [{"type": "image", "image": _convert_image(b, image_format)} for b in inputs["images"]]
    user_content.append({"type": "text", "text": user_text})

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]
    if answer is not None:
        messages.append({"role": "assistant", "content": encode(answer)})
    return messages


def export_vlm_sft_jsonl(
    release_root,
    dataset: str,
    split: str,
    output_path,
    *,
    mode: str = "role_specialized",
    preview: bool = False,
):
    """Export verified Role14 samples as VLM SFT/eval JSONL referencing raw image paths."""
    check(mode in ("role_specialized", "mixed_no_role", "mixed_with_role"), f"Invalid mode: {mode}")
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    raw_root = paths().raw
    count = 0
    with out_file.open("w", encoding="utf-8") as fp:
        for row, archive in Release(release_root).checked(dataset, split, preview=preview):
            inputs = get_inference_input(row, archive)
            role_id = row["role_id"]
            text_msgs = format_vlm_messages(
                inputs,
                role_id=role_id if mode != "mixed_no_role" else None,
                mode=mode,
                image_format="bytes",
                answer=row["supervision"]["answer"],
            )
            # Replace raw PNG bytes with verified raw-relative image refs for compact JSONL storage
            image_refs = [
                archive.image(row["usv_id"], fid).relative_to(raw_root).as_posix()
                for fid in row["provenance"]["source_frame_ids"]
            ]
            user_text = next(c["text"] for c in text_msgs[1]["content"] if c["type"] == "text")
            record = {
                "sample_id": row["sample_id"],
                "role_id": role_id,
                "task_type": row["task_type"],
                "sample_type": row["sample_type"],
                "split": row["split"],
                "mission_id": row["mission_id"],
                "usv_id": row["usv_id"],
                "mode": mode,
                "images": image_refs,
                "messages": [
                    text_msgs[0],
                    {
                        "role": "user",
                        "content": [{"type": "image", "image": ref} for ref in image_refs]
                        + [{"type": "text", "text": user_text}],
                    },
                    text_msgs[2],
                ],
            }
            fp.write(encode(record) + "\n")
            count += 1
    return count
