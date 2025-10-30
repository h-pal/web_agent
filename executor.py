# executor.py
import os
import json
import re  
from typing import Dict
from openai import OpenAI
from dotenv import load_dotenv
from executer_promp import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from playwright.sync_api import Page

load_dotenv()

class Executor:
    def __init__(self, api_key: str, model: str = "gpt-4o"):
        self.client = OpenAI(api_key=api_key)
        self.model = model

    def execute(
        self,
        intent: Dict,
        screenshot_base64: str,
        page_snapshot: str
    ) -> Dict:
        
        user_prompt = USER_PROMPT_TEMPLATE.format(
            intent=json.dumps(intent),
            page_snapshot=page_snapshot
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
            max_tokens=500,
            temperature=0.0
        )

        content = response.choices[0].message.content.strip()
        
        if "```json" in content:
            content = content.split("```json")[1].split("```")[0].strip()
        
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            print(f"[ERROR] LLM returned invalid JSON: {e}")
            print(f"[RAW_CONTENT] {content}")
            return {
                "command": "wait",
                "selector": None,
                "text": None,
                "exact": None,
                "reasoning": "Failed to parse LLM response, waiting."
            }