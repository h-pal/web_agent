# run.py
import json
import asyncio
from orchestrator import Orchestrator # Import the class from the renamed file

async def run_all_tasks():
    """Reads tasks from tasks.json and executes them."""
    try:
        with open("tasks.json", 'r') as f:
            tasks = json.load(f)
    except FileNotFoundError:
        print("Error: tasks.json not found.")
        return
    except json.JSONDecodeError:
        print("Error: tasks.json is not valid JSON.")
        return

    if not isinstance(tasks, list):
        print("Error: tasks.json should contain a JSON list of tasks.")
        return

    print(f"Found {len(tasks)} tasks in tasks.json")

    # Create a single Orchestrator instance to reuse the browser context
    orch = Orchestrator()
    try:
        # Start the browser once
        await orch.start(headless=False) # Or set headless=True if preferred

        for i, task_info in enumerate(tasks):
            goal = task_info.get("goal")
            start_url = task_info.get("start_url")
            task_name = task_info.get("task_name")

            if not all([goal, start_url, task_name]):
                print(f"Skipping task {i+1} due to missing 'goal', 'start_url', or 'task_name'.")
                continue

            print(f"Resetting action history for task {i+1}...")
            orch.action_history = []

            print(f"\n{'#'*20} RUNNING TASK {i+1}: {task_name} {'#'*20}\n")
            await orch.run_task(
                goal=goal,
                start_url=start_url,
                task_name=task_name,
                max_steps=30 # You can adjust max_steps here
            )
            print(f"\n{'#'*20} FINISHED TASK {i+1}: {task_name} {'#'*20}\n")
            # Optional: Add a small delay between tasks
            await asyncio.sleep(5)

    except Exception as e:
        print(f"\n--- An unexpected error occurred during task execution ---")
        print(f"{type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Ensure the browser is closed even if errors occur
        print("Closing browser...")
        await orch.stop()

if __name__ == "__main__":
    asyncio.run(run_all_tasks())