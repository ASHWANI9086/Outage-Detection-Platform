import os
import logging
from openai import AsyncOpenAI

logger = logging.getLogger(__name__)

# Initialize client; defaults to checking OPENAI_API_KEY env var
# If it fails to instantiate or key is missing, we catch it during the call.
try:
    client = AsyncOpenAI()
except Exception as e:
    client = None
    logger.warning("OpenAI client initialization failed. AI summaries will fallback. Error: %s", e)


async def generate_incident_summary(incident_data: dict) -> str:
    """
    Generates a human-actionable dispatch summary for a grid fault.
    Falls back to the deterministic summary if AI fails.
    """
    fallback_summary = incident_data.get("summary", "Fault detected.")
    
    if not client or not os.getenv("OPENAI_API_KEY"):
        return fallback_summary

    prompt = f"""
You are an expert power grid dispatch assistant. Write a concise, 2-3 sentence summary for a repair crew.

Incident Data:
- Fault Type: {incident_data.get('type')}
- Target: {incident_data.get('target')}
- Parent Node (Known Live): {incident_data.get('parent')}
- Child Node (Known Dark): {incident_data.get('child')}
- Affected Poles: {incident_data.get('affected_poles')}
- Confidence Score: {incident_data.get('confidence')}

Requirements:
1. State the suspected fault location clearly.
2. Calculate and mention the affected households (multiply Affected Poles by 4).
3. Explain the confidence score (1.0 = High confidence/known topology, <1.0 = Medium confidence/inferred topology).
4. Suggest an inspection order (e.g., "Start at the known live node [Parent] and trace down to [Child]").
5. Keep it strictly professional and concise. No fluff.

Output ONLY the summary text.
"""

    try:
        response = await client.chat.completions.create(
            model="gpt-3.5-turbo",
            messages=[
                {"role": "system", "content": "You are a concise power grid dispatch assistant."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.3,
            max_tokens=150,
            timeout=5.0
        )
        summary = response.choices[0].message.content.strip()
        if not summary:
            return fallback_summary
        return summary
    except Exception as e:
        logger.error("AI Summarizer failed, using fallback. Error: %s", e)
        return fallback_summary
