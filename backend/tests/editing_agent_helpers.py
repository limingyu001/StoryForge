from __future__ import annotations

from app.agents.director.contracts import (
    Act,
    AudioDecision,
    AudioPlan,
    Brief,
    DirectorPlan,
    EvidenceRefs,
    Framing,
    Shot,
    Source,
    Story,
    Subtitle,
    TextPlan,
)


def make_director_plan(
    project_id: str,
    media_id: str,
    *,
    job_id: str = "job_test",
    session_id: str = "dsn_test",
) -> DirectorPlan:
    shots = [
        Shot(
            shot_id="shot_1",
            shot_key="shk_a1",
            act_id="act_1",
            source=Source(media_id=media_id, in_ms=0, out_ms=3000),
            role="hook",
            purpose="开场",
            evidence_refs=EvidenceRefs(),
            speed=1.0,
            transition_in="cut",
            framing=Framing(mode="original"),
            subtitle=Subtitle(
                text="第一句字幕",
                style="caption_bottom",
                position="bottom",
            ),
            audio=AudioDecision(keep_native=True),
        ),
        Shot(
            shot_id="shot_2",
            shot_key="shk_b2",
            act_id="act_1",
            source=Source(media_id=media_id, in_ms=3000, out_ms=6000),
            role="build",
            purpose="发展",
            evidence_refs=EvidenceRefs(),
            speed=1.0,
            transition_in="dissolve",
            transition_ms=500,
            framing=Framing(mode="crop_center", scale=1.2),
            subtitle=Subtitle(
                text="第二句字幕",
                style="caption_bottom",
                position="bottom",
            ),
            audio=AudioDecision(keep_native=True),
        ),
        Shot(
            shot_id="shot_3",
            shot_key="shk_c3",
            act_id="act_1",
            source=Source(media_id=media_id, in_ms=6000, out_ms=9000),
            role="payoff",
            purpose="收尾",
            evidence_refs=EvidenceRefs(),
            speed=1.0,
            transition_in="fade",
            transition_ms=500,
            framing=Framing(mode="kenburns", scale=1.4),
            subtitle=Subtitle(
                text="第三句字幕",
                style="caption_bottom",
                position="bottom",
            ),
            audio=AudioDecision(keep_native=True),
        ),
    ]
    return DirectorPlan(
        job_id=job_id,
        project_id=project_id,
        session_id=session_id,
        plan_revision=1,
        brief=Brief(),
        story=Story(
            structure="three_act",
            logline="测试片",
            acts=[
                Act(
                    act_id="act_1",
                    purpose="测试",
                    target_ms=9000,
                    media_ids=[media_id],
                )
            ],
        ),
        shots=shots,
        text_plan=TextPlan(),
        audio_plan=AudioPlan(mode="music_over"),
    )