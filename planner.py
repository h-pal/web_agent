# planner.py
import os
import re
import json
from typing import Dict, Optional, List
from openai import OpenAI
from dotenv import load_dotenv
from planner_prompt import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from urllib.parse import urlparse # Import this

load_dotenv()

class Planner:
    def __init__(self, api_key: str, model: str = "gpt-4o"):
        self.client = OpenAI(api_key=api_key)
        self.model = model

    def get_credentials_context(self, current_url: str, credentials: Dict) -> str:
        try:
            domain = urlparse(current_url).netloc
            for key in credentials:
                if key in domain:
                    creds = credentials[key]
                    email = creds.get("email")
                    password = creds.get("password")
                    if email and password:
                        return f"Credentials for {domain}:\nEmail: {email}\nPassword: {password}"
        except Exception:
            pass # Fail silently
        return "None"

    def format_previous_steps(self, history: List[Dict]) -> str:
        if not history:
            return "No previous steps."

        formatted_steps = []
        for i, step_history in enumerate(history):
            formatted_step = {
                "step_number": i + 1,
                "planned_action": step_history['intent']['action_type'],
                "planned_target": step_history['intent']['target'],
                "planned_input": step_history['intent'].get('input', None),
                "step_success": step_history['success']
                # "reasoning": step_history['intent']['reasoning']
            }
            # --- ADD FAILURE CONTEXT ---
            if not step_history['success']:
                executed_action = step_history.get('action', {})
                formatted_step['executed_command'] = executed_action.get('command')
                formatted_step['executed_kwargs'] = executed_action.get('kwargs')
                formatted_step['feedback'] = step_history.get('feedback', 'No feedback available')

            formatted_steps.append(formatted_step)

        return json.dumps(formatted_steps, indent=2)

    def plan(
        self,
        goal: str,
        current_url: str,
        screenshot_base64: str,
        page_snapshot: str, 
        credentials: Dict = None,
        action_history: List[Dict] = None
    ) -> Dict:
        credentials_context = self.get_credentials_context(current_url, credentials or {})
        prev_steps = self.format_previous_steps(action_history or [])

        user_prompt = USER_PROMPT_TEMPLATE.format(
            goal=goal,
            credentials_context=credentials_context,
            page_snapshot=page_snapshot, 
            previous_steps=prev_steps
        )

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": user_prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{screenshot_base64}"}}
            ]}
        ]

        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            max_tokens=600,
            temperature=0.0,
            response_format={"type": "json_object"}
        )

        content = response.choices[0].message.content.strip()

        try:
            parsed_json = json.loads(content)
            
            # The planner doesn't need to track this, but the orchestrator does.
            parsed_json['step_number'] = (len(action_history) + 1) if action_history else 1
            
            return parsed_json
        
        except json.JSONDecodeError:
            print(f"[Planner ERROR] Failed to decode LLM JSON response:\n{content}")
            # Fallback in case of emergency
            return {
                "step_number": (len(action_history) + 1) if action_history else 1,
                "reasoning": "Error: Failed to parse planner response.",
                "action_type": "wait",
                "target": "error state",
                "input": None,
                "goal_complete": False
            }