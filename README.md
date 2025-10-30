# AI Web Agent: Autonomous Web Task Execution

## Project Overview 

This project implements an AI-driven multi-agent system designed to automate tasks on web applications like Asana, Notion, and Linear. It uses a Planner-Executor architecture combined with real-time UI state capture (screenshots and structured snapshots) to navigate and interact with web pages dynamically. The system aims for generalizability, allowing it to potentially handle various tasks across different web platforms by defining goals and leveraging large language models (LLMs) for decision-making and action generation.

---

## Core Concept: Multi-Agent Architecture 

The system operates using a layered agent approach:

1.  **Orchestrator (`orchestrator.py`):** The central controller and the "Hands". It manages the web browser (using Playwright), executes low-level actions, captures the UI state, and coordinates the flow between the Planner and Executor. It also handles the persistent browser context for session management.
2.  **Planner (`planner.py` + `planner_prompt.py`):** The high-level "Strategist". Given the overall goal, the current UI state (screenshot + snapshot), and the history of previous actions (including feedback on failures), it decides the *next logical step* or intent (e.g., "click the 'Save' button," "type 'My Project' into the 'Project name' field").
3.  **Executor (`executor.py` + `executer_promp.py`):** The "Translator". It takes the Planner's high-level intent and the current UI snapshot and translates it into a specific, executable command format that the Orchestrator understands. Its primary job is **robust selector generation**, finding the best way to identify the target element based on the snapshot data.
4.  **Snapshot Generator (`page_snapshot.py` or within `orchestrator.py`):** The agent's "Eyes". This crucial component analyzes the current page (including iframes) and extracts a structured JSON representation of all interactable elements, including their roles, names, and key attributes useful for selection (`id`, `aria-label`, `placeholder`, `data-testid`). This pruned, structured data is far more efficient and reliable for LLMs than raw HTML.

---
## File Structure 
```bash
.
├── output/                    # Generated datasets and screenshots
│   ├── datasets/              # Task execution logs (JSON) - naming might vary
│   └── screenshots/           # Screenshots captured during execution
│       └── {task_name}/       # Screenshots for a specific task
│           └── step_0.png
│           └── step_1.png
│           └── ...
├── my_playwright_profile/     # Saved browser state (cookies, local storage)
├── orchestrator.py            # Orchestrator class definition
├── planner.py                 # Planner class definition
├── executor.py                # Executor class definition
├── page_snapshot.py           # Snapshot generation logic (if externalized)
├── planner_prompt.py          # System and user prompt templates for the Planner LLM
├── executer_promp.py          # System and user prompt templates for the Executor LLM
├── run.py                     # Main execution script - reads tasks and runs the orchestrator
├── tasks.json                 # Defines the automation tasks (goal, start URL, name)
├── requirements.txt           # Project dependencies
└── .env                       # Environment variables (API keys, credentials)

```
---

## Component Breakdown 

### `orchestrator.py` (`Orchestrator` Class)

* **Role:** Manages browser state, executes actions, captures UI, orchestrates Planner/Executor calls, and maintains action history with feedback.
* **Browser Management:** Uses `playwright.chromium.launch_persistent_context` to maintain login sessions across runs, saving state to `./my_playwright_profile`. Handles browser startup (`start`) and cleanup (`stop`).
* **State Capture:**
    * `screenshot()`: Captures a PNG screenshot of the current page, resizes it, and returns it as a base64 string.
    * Calls `get_page_snapshot()` (either internal or imported) to get the structured JSON representation of interactable UI elements.
* **Action Execution (`execute_command`, `_click`, `_focus_and_type`, etc.):**
    * `execute_command`: Acts as a dispatcher, taking the `command` and `kwargs` from the Executor and calling the appropriate private helper method (e.g., `_click`). It wraps execution in error handling and returns a `(success, feedback_string)` tuple.
    * `_click`: Implements robust clicking logic. It detects if the `selector` is a simple name or a complex CSS/XPath string.
        * For simple names (when `exact=True`), it tries finding the element by role (`button`, `link`, `menuitem`) and then falls back to `get_by_text`. It includes special logic for potentially ambiguous names like "Add property".
        * For complex selectors or `exact=False`, it uses `page.locator()` directly.
        * Crucially, it includes a **retry mechanism with `force=True`** if the initial click fails due to pointer event interception (elements being covered by overlays).
        * Returns detailed `SUCCESS:` or `FAILURE:` feedback.
    * `_focus_and_type`: Handles typing into fields. Includes **specific fallback logic** for Notion's tricky title field (trying multiple potential selectors like `[aria-label='Start typing to edit text']` and `[placeholder='Untitled']`). Returns success/failure feedback.
    * Other helpers (`_fill`, `_keyboard_type`) provide basic functionality and feedback.
* **Orchestration Loop (`run_task`):**
    * Takes a `goal`, `start_url`, and `task_name`.
    * Navigates to the start URL.
    * Enters a loop for `max_steps`:
        1.  Captures `screenshot_b64` and `snapshot_json`.
        2.  Calls `planner.plan()`, passing the goal, current state, credentials, and `action_history`.
        3.  **Checks if Planner returned `action_type: complete`**; if so, breaks the loop.
        4.  Calls `executor.execute()` with the Planner's intent and current state.
        5.  Calls `self.execute_command()` with the Executor's output.
        6.  Captures the `(success, feedback)` result.
        7.  Appends the intent, executed action, success status, and **detailed feedback** to `self.action_history`.
        8.  If `success` is `False`, logs the failure and continues (allowing the Planner to replan using the feedback).
        9.  Checks `goal_complete` flag from the Planner *after* execution; breaks loop if `True` and `success`.
    * Saves the execution trace (`steps` list with screenshots) to `output/dataset_{task_name}.json`.

### `page_snapshot.py` (`get_page_snapshot` function)

* **Role:** Analyzes the current page (and its iframes) to produce a structured, pruned JSON representation of interactable elements for the LLMs.
* **Waiting Strategy:** Implements a multi-stage wait (`load`, `asyncio.sleep`, `try networkidle`) suitable for complex Single Page Applications.
* **iFrame Handling:** Detects all frames on the page, iterates through potentially relevant ones (skipping blank/tracker frames), and calls `_extract_elements_from_frame` for each.
* **Element Extraction (`_extract_elements_from_frame`):**
    * Uses a very broad CSS selector to find a wide range of potential interactive elements (buttons, inputs, roles, aria-labels, placeholders, test IDs, contenteditable, divs/spans with relevant classes).
    * Filters elements based on visibility and enabled status (using `is_visible`, `is_enabled`).
    * Extracts a comprehensive set of attributes (role, tag, aria-label, placeholder, data-testid, id, text, position, etc.), storing internal processing fields with a `_` prefix.
    * Includes sophisticated, multi-priority logic to determine the best human-readable `name` for the Planner, prioritizing `aria-label`, then associated `<label>`, then `placeholder`, then visible text, then other fallbacks.
* **De-duplication & Sorting:** Removes duplicate elements (prioritizing visible ones) and sorts the final list by frame and then visual position (top-to-bottom, left-to-right).
* **Pruning:** Critically, it **filters the extensive extracted data** down to only the fields the LLMs actually need (`role`, `name`, `aria_label`, `placeholder`, `data_testid`, `id`, `text`) before returning the final JSON string. This drastically reduces token count.

### `planner.py` (`Planner` Class & `planner_prompt.py`)

* **Role:** Decides the next high-level action based on the goal, current state, and history.
* **Inputs:** Goal, URL, screenshot, **snapshot (JSON)**, credentials, action history (including detailed feedback on failures).
* **Prompt (`planner_prompt.py`):**
    * Instructs the LLM to act as a fine-grained planner.
    * Emphasizes using the **snapshot** as the source of truth for elements.
    * Includes key strategic rules: Goal-Driven Context (re-evaluating goal), Form Strategy (top-to-bottom), Menu/Dropdown Strategy (targeting items within), **Error Analysis & Recovery** (using `feedback` to adapt the plan), and revised Goal Completion (verifying after action).
    * Defines available `action_types` (`click`, `focus_and_type`, `press`, `wait_for_dynamic_content`, `Maps`, `wait`, `complete`).
    * Requires strict **JSON output**.
* **Functionality (`Planner` Class):**
    * `format_previous_steps`: Formats the `action_history` into JSON, crucially including `executed_command`, `executed_kwargs`, and `feedback` for failed steps.
    * `get_credentials_context`: Extracts relevant credentials based on the current domain.
    * `plan`: Constructs the prompt, calls the OpenAI API (forcing JSON output using `response_format`), parses the result, and adds the `step_number`.

### `executor.py` (`Executor` Class & `executer_promp.py`)

* **Role:** Translates the Planner's intent into a specific command with a robust selector.
* **Inputs:** Planner's intent JSON, screenshot, **snapshot (JSON)**.
* **Prompt (`executer_promp.py`):**
    * Instructs the LLM to act as a Playwright selector generator.
    * Tells it to use the **snapshot** to find the element matching the Planner's `target`.
    * Defines the **Selector Generation Strategy:**
        1.  Analyze Planner `target`.
        2.  Clean target name (remove shortcuts).
        3.  Find element in snapshot.
        4.  Check for relational context in `target`.
        5.  Generate selector:
            * No Context: Use attribute hierarchy (`data_testid` > `id` > `aria_label` > `placeholder` > `name`/text).
            * Context: Generate relative selector (`>>`, XPath).
        6.  Aim for uniqueness.
    * Forbids using CSS classes.
    * Defines available `command`s and the expected `kwargs` for each (emphasizing that the output `selector` is the key generated value).
    * Requires strict **JSON output**.
* **Functionality (`Executor` Class):**
    * `execute`: Constructs the prompt, calls the OpenAI API (forcing JSON output), parses the result. (The redundant `get_page_snapshot` method should be removed).

### `run.py`

* **Role:** The main script to run the automation tasks.
* Reads task definitions (goal, start URL, name) from `tasks.json`.
* Initializes the `Orchestrator`.
* Starts the browser (`orch.start`).
* Loops through each task.
* Stops the browser (`orch.stop`) in a `finally` block to ensure cleanup.

### `tasks.json`

* A simple JSON list defining the automation workflows to run. Each object contains `task_name`, `goal`, and `start_url`.

### `.env`

* Stores sensitive information like `OPENAI_API_KEY` and website credentials (`NOTION_EMAIL`, `ASANA_PASSWORD`, etc.). Loaded using `python-dotenv`.

---

## Workflow Summary (Single Step) 

1.  **`run.py`** starts a task.
2.  **`Orchestrator.run_task`** loop begins.
3.  **Orchestrator** captures `screenshot` and calls `get_page_snapshot()` to get `snapshot_json`.
4.  **Orchestrator** calls `planner.plan(goal, ..., snapshot_json, action_history)`.
5.  **Planner** constructs a prompt including the goal, snapshot, and detailed history (with feedback from the *previous* step's execution). It asks the LLM for the next high-level step.
6.  **Planner** receives JSON `intent` (e.g., `{action_type: "click", target: "Board tab next to List"}`).
7.  **Orchestrator** calls `executor.execute(intent, ..., snapshot_json)`.
8.  **Executor** constructs a prompt asking the LLM to generate a robust selector for the `target` based on the `snapshot_json` and its rules.
9.  **Executor** receives JSON `action` (e.g., `{command: "click", kwargs: {"selector": "[role='tab'][aria-label='List'] >> xpath=following-sibling::*[@role='tab'][@aria-label='Board']"}}`).
10. **Orchestrator** calls `self.execute_command(action['command'], **action['kwargs'])`.
11. **`execute_command`** calls the appropriate helper (e.g., `_click`).
12. **`_click`** uses Playwright (`page.locator`, `get_by_role`, etc.) with fallbacks and force-click logic to perform the action. It returns detailed `feedback` (SUCCESS or FAILURE + reasons).
13. **Orchestrator** receives `(success, feedback)` from `execute_command`.
14. **Orchestrator** appends the `intent`, `action`, `success`, and `feedback` to `action_history`.
15. **Orchestrator** checks if the goal is complete; if not, the loop continues to the next step, using the updated history.

---

## Setup & Running 

1.  **Dependencies:** Install required packages (listed in `requirements.txt`):
    ```bash
    pip install -r requirements.txt
    playwright install chromium # Or other browsers
    ```
2.  **Environment:** Create a `.env` file in the root directory with your keys and credentials:
    ```env
    OPENAI_API_KEY="sk-..."
    NOTION_EMAIL="your_notion@email.com"
    NOTION_PASSWORD="your_notion_password"
    ASANA_EMAIL="your_asana@email.com"
    ASANA_PASSWORD="your_asana_password"
    # Add other credentials as needed
    ```
> **Note:** For services requiring authentication (Linear.app), you'll need to manually log in first. Run a dummy task, complete the login process, then kill the instance - this preserves session cookies in the browser profile for automated tasks.

3. **Tasks:** Define automation tasks in `tasks.json` with these fields:

| Field | Description | Example |
|-------|-------------|---------|
| **`task_name`** | Unique identifier for output files | `asana_create_project` |
| **`goal`** | Natural language objective for the AI agent | `"Create a new blank project named 'Harry's Project'"` |
| **`start_url`** | Initial URL to begin automation | `"https://app.asana.com"` |

**Example:**
```json
[
  {
    "task_name": "asana_create_project",
    "goal": "Create a new blank project in Asana named 'Harry's Project'.",
    "start_url": "https://app.asana.com"
  },
  {
    "task_name": "invite_user_to_linear_workspace",
    "goal": "Invite a new user to the Linear workspace with the email 'eloc@example.com'.",
    "start_url": "https://linear.app"
  }
]
```

4.  **Run:** Execute the main script:
    ```bash
    python run.py
    ```

---

## Output 

* **Screenshots:** `output/screenshots/{task_name}/step_{n}.png` provides a visual trace of the agent's execution.
* **Dataset:** `output/dataset_{task_name}.json` provides a structured log of the Planner's decisions (reasoning, action, target, input) for each step, linked to the corresponding screenshot. This dataset is valuable for analyzing the agent's behavior and potentially for fine-tuning models.

---

## Key Design Decisions Rationale 

* **Snapshot vs. HTML:** The structured JSON snapshot is preferred over raw HTML because it's significantly smaller (token efficiency), less noisy, and provides semantically meaningful information (roles, names) that aligns better with how LLMs process information, leading to more reliable selector generation by the Executor.
* **Planner/Executor Separation:** Separates high-level strategic planning (Planner) from low-level command generation and selector finding (Executor), making the system more modular and prompts more focused.
* **Detailed Feedback Loop:** Providing specific execution feedback (success/failure, error messages, selectors tried) to the Planner allows it to learn from mistakes and adapt its strategy, crucial for handling errors and ambiguity.
* **Persistent Context:** Using Playwright's persistent context simplifies session management and avoids repeated logins.
* **Robust Execution Helpers:** The Orchestrator's helper functions (`_click`, `_focus_and_type`) contain specific logic (fallbacks, force clicks) derived from debugging, making the "hands" more resilient to common web automation challenges.