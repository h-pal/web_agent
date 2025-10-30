import os
import json
import asyncio
import base64
from io import BytesIO
from typing import Dict, List, Tuple
from PIL import Image
from dotenv import load_dotenv
from playwright.async_api import async_playwright, Page, Playwright, BrowserContext, TimeoutError as PlaywrightTimeoutError
from planner import Planner
from executor import Executor
from page_snapshot import get_page_snapshot

load_dotenv()

class Orchestrator:
    def __init__(self):
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("Set OPENAI_API_KEY")
        self.planner = Planner(api_key)
        self.executor = Executor(api_key)
        
        self.playwright: Playwright = None
        self.context: BrowserContext = None
        self.page: Page = None
        
        self.action_history: List[Dict] = []
        self.credentials = {
            "notion": {
                "email": os.getenv("NOTION_EMAIL"),
                "password": os.getenv("NOTION_PASSWORD")
            },
            "asana": {
                "email": os.getenv("ASANA_EMAIL"),
                "password": os.getenv("ASANA_PASSWORD")
            }
        }

    async def start(self, headless: bool = False):
        self.playwright = await async_playwright().start()
        
        try:
            self.context = await self.playwright.chromium.launch_persistent_context(
                user_data_dir="./my_playwright_profile",
                headless=headless,
                slow_mo=50,
                args=[
                    '--disable-blink-features=AutomationControlled',
                ],
                accept_downloads=True,
                viewport={'width': 1280, 'height': 720},
                locale='en-US',
            )
            self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            print("[INIT] Persistent context launched. Profile: './my_playwright_profile'")
        except Exception as e:
            print(f"[ERROR] Could not launch persistent context: {e}")
            if self.playwright:
                await self.playwright.stop()
            exit()

    async def stop(self):
        if self.context:
            await self.context.close()
        if self.playwright:
            await self.playwright.stop()
        print("[CLOSE] Context closed. Session saved to profile.")

    async def screenshot(self) -> str:
        img_data = await self.page.screenshot()
        img = Image.open(BytesIO(img_data))
        img.thumbnail((1280, 720), Image.Resampling.LANCZOS)
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        return base64.b64encode(buffered.getvalue()).decode()

    async def html(self) -> str:
        """
        Gets the full, cleaned HTML of the page.
        """
        print("[ORCHESTRATOR] Getting raw HTML...")
        try:
            html = await self.page.content()
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, 'html.parser')
            for tag in soup(["script", "style", "svg", "path"]):
                tag.decompose()
            return str(soup)
        except Exception as e:
            print(f"[HTML ERROR] {e}")
            return "<html><body>Error getting HTML</body></html>"

    async def execute_command(self, command, **kwargs) -> Tuple[bool, str]:
        """
        Execute a command and return (success, feedback_message)
        """
        feedback = ""
        
        try:
            if command == 'navigate':
                url = kwargs['url']
                print(f"[NAVIGATE] {url}")
                await self.page.goto(url, wait_until="networkidle")
                feedback = f"Successfully navigated to {url}"
                return True, feedback

            elif command == 'fill':
                selector = kwargs['selector']
                text = kwargs['text']
                print(f"[FILL] {selector} -> {text}")
                feedback = await self._fill(selector, text)
                success = "Successfully" in feedback
                return success, feedback

            elif command == 'click':
                selector = kwargs['selector']
                exact = kwargs.get('exact', False)
                print(f"[CLICK] {selector}, exact={exact}")
                feedback = await self._click(selector, exact)
                success = "Successfully" in feedback
                return success, feedback

            elif command == 'wait_for_dynamic_content':
                selector = kwargs['selector']
                timeout = kwargs.get('timeout', 15000)
                print(f"[WAIT] Waiting for {selector}")
                await self.page.wait_for_selector(selector, state='visible', timeout=timeout)
                feedback = f"Successfully found {selector}"
                return True, feedback

            elif command == 'press':
                key = kwargs['key']
                print(f"[PRESS] Pressing key: {key}")
                await self.page.keyboard.press(key)
                feedback = f"Successfully pressed key: {key}"
                return True, feedback
                
            elif command == 'keyboard_type':
                selector = kwargs['selector']
                text = kwargs['text']
                print(f"[TYPE] {selector} -> {text}")
                feedback = await self._keyboard_type(selector, text)
                success = "Successfully" in feedback
                return success, feedback

            elif command == 'focus_and_type':
                selector = kwargs['selector']
                text = kwargs['text']
                print(f"[FOCUS_TYPE] {selector} -> {text}")
                feedback = await self._focus_and_type(selector, text)
                success = "Successfully" in feedback
                return success, feedback

            elif command == 'wait':
                delay = kwargs.get('seconds', 2)
                print(f"[WAIT] Waiting {delay} seconds")
                await asyncio.sleep(delay)
                feedback = f"Waited {delay} seconds"
                return True, feedback

            else:
                print(f"[WARN] Unknown command: {command}")
                feedback = f"Unknown command: {command}"
                return False, feedback

        except PlaywrightTimeoutError as e:
            error_msg = f"Timeout error: {str(e)}"
            print(f"[EXECUTION ERROR] {error_msg}")
            return False, error_msg
        except Exception as e:
            error_msg = f"{type(e).__name__}: {str(e)}"
            print(f"[EXECUTION ERROR] {error_msg}")
            return False, error_msg

    async def run_task(
        self,
        goal: str,
        start_url: str,
        task_name: str,
        max_steps: int = 30
    ):
        os.makedirs(f"output/screenshots/{task_name}", exist_ok=True)
        step = 0
        screenshot_count = 0
        steps = []

        print(f"\n{'='*60}")
        print(f"GOAL: {goal}")
        print(f"{'='*60}\n")

        success, feedback = await self.execute_command('navigate', url=start_url)

        for step in range(max_steps):
            print(f"\n--- STEP {step + 1} ---")

            print("[ORCHESTRATOR] Short delay before screenshot...")
            await asyncio.sleep(2)

            screenshot_b64 = await self.screenshot()
            snapshot_json = await get_page_snapshot(self.page)
            
            # with open("snapshot_json.json", "w") as f:
            #     json.dump(snapshot_json, f, indent=2)
            
            screenshot_path = f"output/screenshots/{task_name}/step_{screenshot_count}.png"
            with open(screenshot_path, "wb") as f:
                f.write(base64.b64decode(screenshot_b64))
            screenshot_count += 1

            # === PLANNER ===
            try:
                # Pass the previous action's feedback to the planner
                intent = self.planner.plan(
                    goal=goal,
                    current_url=self.page.url,
                    screenshot_base64=screenshot_b64,
                    page_snapshot=snapshot_json,
                    credentials=self.credentials,
                    action_history=self.action_history
                )
            except Exception as e:
                print(f"Planner error: {e}")
                break

            print(f"PLANNER → Step {intent['step_number']}")
            print(f"  Action: {intent['action_type']} → {intent['target']}")
            if intent['input']:
                print(f"  Input: {'[PASSWORD]' if 'password' in str(intent['input']).lower() else intent['input']}")
            print(f"  Reasoning: {intent['reasoning'][:150]}...")

            steps.append({
                "step_number": intent["step_number"],
                "reasoning": intent["reasoning"],
                "action_type": intent["action_type"],
                "target": intent["target"],
                "input": intent["input"],
                "screenshot": screenshot_path
            })

            # === EXECUTOR ===
            executor_input = {
                "action_type": intent["action_type"],
                "target": intent["target"],
                "input": intent["input"]
            }
            action = self.executor.execute(executor_input, screenshot_b64, snapshot_json)
            print(f"EXECUTOR → {action.get('command')}: {action.get('kwargs')}")

            # === EXECUTE ===
            command = action.get('command')
            kwargs = action.get('kwargs', {})
            
            if not command:
                feedback = "LLM returned no command"
                print(f"Action failed – {feedback}")
                self.action_history.append({
                    "intent": intent, 
                    "action": action, 
                    "success": False,
                    "feedback": feedback
                })
                continue

            success, feedback = await self.execute_command(command, **kwargs)
            
            print(f"[FEEDBACK] {feedback}")
            
            self.action_history.append({
                "intent": intent, 
                "action": action, 
                "success": success,
                "feedback": feedback
            })

            # --- Check for goal completion *after* executing the action ---
            if intent.get("goal_complete") and success:
                print("GOAL ACHIEVED!")
                break

            if not success:
                print(f"Action failed – replanning with feedback: {feedback}")
            
            await asyncio.sleep(1)

        dataset = {"goal": goal, "steps": steps}
        with open(f"output/dataset_{task_name}.json", "w") as f:
            json.dump(dataset, f, indent=2)
        print(f"Dataset → output/dataset_{task_name}.json")

    # --- Helper methods with feedback ---
    
    async def _fill(self, selector, text) -> str:
        """Fill a field and return feedback"""
        try:
            el = self.page.locator(selector).first
            await el.wait_for(state="visible", timeout=15000)
            await el.fill(text)
            await self.page.wait_for_timeout(300)
            return f"Successfully filled '{selector}' with text"
        except Exception as e:
            return f"Failed to fill '{selector}': {str(e)}"

    async def _click(self, selector, exact=False) -> str:
        """
        Clicks an element, handling simple names, complex selectors, roles,
        and retrying with force=True for pointer interception errors.
        Returns detailed feedback string.
        """
        target_locator: Locator = None
        feedback_parts = []
        failure_prefix = "FAILURE: "
        success_prefix = "SUCCESS: "
        locator_string_for_feedback = "" # Store the final locator string used

        try:
            is_complex_selector = any(c in selector for c in ['#', '.', '[', '>', '+', '*', '>>', 'xpath='])
            feedback_parts.append(f"Selector type detected as {'complex' if is_complex_selector else 'simple name'}.")

            if exact and not is_complex_selector:
                # Try Roles/Text
                roles_to_try = ["button", "link", "menuitem"]
                found_by_role = False
                for role in roles_to_try:
                    feedback_parts.append(f"Trying role '{role}'")
                    try:
                        locator = self.page.get_by_role(role, name=selector, exact=True)
                        count = await locator.count()
                        if count > 0:
                            feedback_parts.append(f"Found {count} elements with role '{role}'")
                            target_locator = locator.last if selector == "Add property" and count > 1 else locator.first
                            locator_string_for_feedback = f"get_by_role('{role}', name='{selector}', exact=True)"
                            found_by_role = True
                            break
                    except Exception: continue # Ignore errors finding roles

                if not found_by_role:
                    feedback_parts.append("Could not find by role, trying by text")
                    try:
                        locator = self.page.get_by_text(selector, exact=True)
                        count = await locator.count()
                        if count > 0:
                            feedback_parts.append(f"Found {count} text elements matching '{selector}'")
                            if count > 1: feedback_parts.append(f"WARNING: Multiple ({count}) elements found via text, using first.")
                            target_locator = locator.last if selector == "Add property" and count > 1 else locator.first
                            locator_string_for_feedback = f"get_by_text('{selector}', exact=True)"
                        else:
                            feedback_parts.append("Not found by text either.")
                    except Exception as e: feedback_parts.append(f"Error checking text: {e}")

            else:
                # Use page.locator() directly
                locator_string_for_feedback = f"page.locator('{selector}')"
                feedback_parts.append(f"Using {locator_string_for_feedback}")
                try:
                    locator = self.page.locator(selector)
                    count = await locator.count()
                    if count > 0:
                         feedback_parts.append(f"Found {count} element(s).")
                         target_locator = locator.first
                    else:
                        feedback_parts.append("No elements found.")
                except Exception as e: feedback_parts.append(f"Error: {e}")

            # --- Check if we found a target ---
            if not target_locator:
                error_msg = f"Could not find any element matching '{selector}'. Search log: " + "; ".join(feedback_parts)
                print(f"  -> CLICK FAILED: {error_msg}")
                return failure_prefix + error_msg

            # --- Proceed with the click ---
            final_selector_used = locator_string_for_feedback or selector # For feedback message
            try:
                # First attempt: normal click
                print(f"  -> Attempting standard click on element found via '{final_selector_used}'...")
                await target_locator.click(timeout=15000) # Standard timeout first

            except PlaywrightTimeoutError as e:
                # Check if the error is the specific interception error
                error_text = str(e)
                if "intercepts pointer events" in error_text.lower():
                    print("  -> Standard click failed due to interception. Retrying with force=True...")
                    feedback_parts.append("Standard click intercepted, retrying with force=True")
                    try:
                        await target_locator.click(force=True, timeout=5000) # Shorter timeout for force click
                    except Exception as force_e:
                        error_msg = f"Force click also failed on element identified by '{final_selector_used}'. Error: {force_e}. Search log: " + "; ".join(feedback_parts)
                        print(f"  -> CLICK FAILED: {error_msg}")
                        return failure_prefix + error_msg
                else:
                    # If it was a different timeout error (e.g., element not visible), re-raise or handle
                    error_msg = f"Timeout waiting for/clicking element identified by '{final_selector_used}'. Error: {e}. Search log: " + "; ".join(feedback_parts)
                    print(f"  -> CLICK FAILED: {error_msg}")
                    return failure_prefix + error_msg

            except Exception as e:
                 error_msg = f"Unexpected error during click action on element identified by '{final_selector_used}'. Error: {e}. Search log: " + "; ".join(feedback_parts)
                 print(f"  -> CLICK FAILED: {error_msg}")
                 return failure_prefix + error_msg

            # If either click succeeded
            await self.page.wait_for_timeout(500)
            success_msg = f"Successfully clicked element identified by '{final_selector_used}'. Search log: " + "; ".join(feedback_parts)
            print(f"  -> Click successful on '{selector}'.")
            return success_prefix + success_msg

        except Exception as outer_e:
            # Catch-all for unexpected errors during setup
            error_msg = f"Unexpected error in _click setup for selector '{selector}': {str(outer_e)}. Search log: " + "; ".join(feedback_parts)
            print(f"  -> CLICK FAILED: {error_msg}")
            return failure_prefix + error_msg

    async def _keyboard_type(self, selector, text) -> str:
        """Type text and return feedback"""
        try:
            locator = self.page.locator(selector).first
            await locator.wait_for(state="visible", timeout=15000)
            await locator.click()
            await self.page.keyboard.type(text)
            await self.page.wait_for_timeout(300)
            return f"Successfully typed into '{selector}'"
        except Exception as e:
            return f"Failed to type into '{selector}': {str(e)}"
            
    async def _focus_and_type(self, selector, text) -> str:
        """Focus and type with feedback"""
        locator = self.page.locator(selector).first
        feedback_parts = []
        
        try:
            await locator.wait_for(state="visible", timeout=5000)
            feedback_parts.append(f"Found selector '{selector}'")
        except PlaywrightTimeoutError:
            print(f"  -> Note: Selector '{selector}' failed. Trying fallbacks...")
            feedback_parts.append(f"Selector '{selector}' not found, trying fallbacks")
            
            if selector == "[aria-label='Title']":
                print("  -> Trying Notion title fallback: [placeholder='Untitled']")
                locator = self.page.locator("[placeholder='Untitled']").first
                feedback_parts.append("Using fallback selector: [placeholder='Untitled']")
            else:
                raise
        
        try:
            await locator.wait_for(state="visible", timeout=15000)
            
            print("  -> Forcing focus...")
            await locator.focus()
            await self.page.wait_for_timeout(200)
            
            print("  -> Typing...")
            await self.page.keyboard.type(text)
            await self.page.wait_for_timeout(300)
            
            return f"Successfully focused and typed into element. " + "; ".join(feedback_parts)
        except Exception as e:
            return f"Failed to focus and type: {str(e)}. " + "; ".join(feedback_parts)


# async def main():
#     orch = Orchestrator()
#     try:
#         await orch.start(headless=False)
#         await orch.run_task(
#             goal="Log in to Notion application.",
#             start_url="https://notion.so",
#             task_name="notion_login"
#         )
#     finally:
#         await orch.stop()

# if __name__ == "__main__":
#     asyncio.run(main())