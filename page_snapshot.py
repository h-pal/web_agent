"""
Page snapshot utilities for extracting page elements and structure.
"""
import json
import asyncio
from typing import Dict, List, Any
from playwright.async_api import Page, Frame


async def get_page_snapshot(page: Page) -> str:
    """
    Gets a comprehensive JSON snapshot including all interactable elements,
    optimized for dynamic web apps with modals, overlays, and iframes.
    Returns only LLM-relevant fields to minimize token usage.
    """
    print("[SNAPSHOT] Generating comprehensive page snapshot...")
    try:
        # More robust waiting strategy
        await page.wait_for_load_state('load', timeout=15000)
        
        print("[SNAPSHOT] Waiting for dynamic content to render...")
        await asyncio.sleep(3)  # Longer wait for heavy SPAs like Asana
        
        try:
            await page.wait_for_load_state('networkidle', timeout=5000)
        except:
            pass  # Continue even if networkidle times out

        all_elements_data = []
        
        # --- Check for iframes first ---
        print("[SNAPSHOT] Checking for iframes...")
        frames = page.frames
        print(f"[SNAPSHOT] Found {len(frames)} frames (including main)")
        
        for frame_idx, frame in enumerate(frames):
            try:
                frame_url = frame.url
                print(f"[SNAPSHOT] Processing frame {frame_idx}: {frame_url[:100]}")
                
                # Skip about:blank and other non-content frames
                if frame_url in ['about:blank', '']:
                    continue
                
                elements_data = await _extract_elements_from_frame(frame, frame_idx)
                all_elements_data.extend(elements_data)
                print(f"[SNAPSHOT] Found {len(elements_data)} elements in frame {frame_idx}")
                
            except Exception as e:
                print(f"[SNAPSHOT] Error processing frame {frame_idx}: {e}")
                continue

        # --- De-duplicate using full data ---
        unique_elements = {}
        for data in all_elements_data:
            # Create composite key for deduplication
            key = (
                data['_frame_index'],
                data['_role'],
                data['name'],
                data['_type'],
                data['_visible']
            )
            
            # Keep the visible version if duplicate exists
            if key not in unique_elements:
                unique_elements[key] = data
            elif data['_visible'] and not unique_elements[key]['_visible']:
                unique_elements[key] = data

        # --- Sort by frame, then position ---
        result = list(unique_elements.values())
        result.sort(key=lambda x: (
            x['_frame_index'],
            not x['_visible'],
            x['_position']['y'] if x.get('_position') else 9999,
            x['_position']['x'] if x.get('_position') else 9999
        ))

        # --- Prune to LLM-relevant fields only ---
        # Only keep fields actually used for planning and selector building
        pruned_result = []
        for element in result:
            llm_element = {
                'role': element['_role'],
                'name': element['name']
            }
            
            # Add selector attributes only if they exist
            # These are the attributes Executor can use to build selectors
            if element.get('aria_label'):
                llm_element['aria_label'] = element['aria_label']
            if element.get('placeholder'):
                llm_element['placeholder'] = element['placeholder']
            if element.get('data_testid'):
                llm_element['data_testid'] = element['data_testid']
            if element.get('id'):
                llm_element['id'] = element['id']
            if element.get('text') and element['text'] != element['name']:
                # Only include text if it's different from name (avoid redundancy)
                llm_element['text'] = element['text']
            
            pruned_result.append(llm_element)

        print(f"[SNAPSHOT] Captured {len(pruned_result)} unique interactive elements across all frames")
        return json.dumps(pruned_result, indent=2)

    except Exception as e:
        print(f"[SNAPSHOT ERROR] Failed to generate snapshot: {e}")
        import traceback
        traceback.print_exc()
        return "[]"


async def _extract_elements_from_frame(frame: Frame, frame_idx: int) -> List[Dict[str, Any]]:
    """
    Helper method to extract elements from a specific frame.
    Returns elements with internal fields prefixed with _ for processing.
    """
    elements_data = []
    
    # --- Expanded selector for modern web apps ---
    selector = '''
        button, a, input, textarea, select,
        [role="button"], [role="link"], [role="textbox"], [role="menuitem"], 
        [role="option"], [role="combobox"], [role="tab"], [role="checkbox"],
        [role="radio"], [role="switch"], [role="dialog"], [role="menu"],
        [role="listbox"], [role="searchbox"], [role="slider"],
        [aria-label], [placeholder], [data-testid], [data-test-id],
        [contenteditable="true"], [onclick],
        div[class*="button" i], div[class*="clickable" i], 
        div[class*="input" i], span[class*="button" i],
        [class*="modal" i], [class*="dialog" i], [class*="popup" i],
        [class*="dropdown" i], [class*="menu" i]
    '''
    
    try:
        elements = await frame.query_selector_all(selector)
    except Exception as e:
        print(f"[SNAPSHOT] Could not query frame: {e}")
        return []
    
    processed_elements = set()

    for el in elements:
        try:
            # Check if element still exists in DOM
            try:
                is_visible = await el.is_visible()
            except:
                continue
            
            # Get unique identifier
            try:
                element_handle = await el.evaluate_handle('(element) => element')
                element_uid = element_handle._guid
            except:
                element_uid = id(el)
            
            if element_uid in processed_elements:
                continue
            processed_elements.add(element_uid)

            # --- Check interactability ---
            try:
                is_enabled = await el.is_enabled()
            except:
                is_enabled = True
            
            # Get basic attributes
            try:
                tag_name = (await el.evaluate('el => el.tagName')).lower()
            except:
                continue
            
            role = await el.get_attribute('role')
            
            structural_roles = ['dialog', 'menu', 'listbox', 'modal', 'alertdialog']
            if not is_visible and role not in structural_roles:
                continue

            # --- Extract attributes ---
            # Use _ prefix for internal processing fields
            # No prefix for LLM-relevant fields
            attrs = {
                # Internal processing fields (prefixed with _)
                '_role': role or tag_name,
                '_tag': tag_name,
                '_type': await el.get_attribute('type'),
                '_visible': is_visible,
                '_enabled': is_enabled,
                '_frame_index': frame_idx,
                '_position': None,
                
                # LLM-relevant selector fields (no prefix)
                'name': None,
                'aria_label': await el.get_attribute('aria-label'),
                'placeholder': await el.get_attribute('placeholder'),
                'data_testid': await el.get_attribute('data-testid') or await el.get_attribute('data-test-id'),
                'id': await el.get_attribute('id'),
                'text': None
            }

            # Get text content
            try:
                text = await el.inner_text()
                attrs['text'] = ' '.join(text.split()).strip() if text else None
            except:
                try:
                    text = await el.text_content()
                    attrs['text'] = ' '.join(text.split()).strip() if text else None
                except:
                    pass

            # --- Advanced name determination ---
            best_name = None
            
            # Priority 1: Explicit labels
            if attrs['aria_label']:
                best_name = attrs['aria_label']
            
            # Priority 2: Associated label (for inputs)
            elif tag_name in ['input', 'textarea', 'select'] and attrs['id']:
                try:
                    label = await frame.query_selector(f'label[for="{attrs["id"]}"]')
                    if label:
                        label_text = await label.inner_text()
                        best_name = ' '.join(label_text.split()).strip()
                except:
                    pass
            
            # Priority 3: Placeholder
            if not best_name and attrs['placeholder']:
                best_name = attrs['placeholder']
            
            # Priority 4: Visible text
            if not best_name and attrs['text'] and len(attrs['text']) > 0:
                best_name = attrs['text']
            
            # Priority 5: Title attribute
            if not best_name:
                title = await el.get_attribute('title')
                if title:
                    best_name = title
            
            # Priority 6: Smart fallbacks based on context
            if not best_name:
                input_value = await el.get_attribute('value') if tag_name == 'input' else None
                href = await el.get_attribute('href') if tag_name == 'a' else None
                
                if input_value:
                    best_name = f"input with value '{input_value}'"
                elif attrs['_type'] == 'submit':
                    best_name = 'submit button'
                elif attrs['_type'] == 'search':
                    best_name = 'search input'
                elif attrs['_type'] == 'text':
                    best_name = 'text input'
                elif attrs['_type'] == 'email':
                    best_name = 'email input'
                elif href:
                    best_name = f"link to {href[:50]}"
                elif attrs['id']:
                    clean_id = attrs['id'].replace('-', ' ').replace('_', ' ')
                    best_name = f"{tag_name} '{clean_id}'"
            
            # Skip if still no name
            if not best_name:
                continue

            attrs['name'] = best_name[:200]

            # --- Calculate element position (for sorting/deduplication) ---
            try:
                bbox = await el.bounding_box()
                if bbox:
                    attrs['_position'] = {
                        'x': round(bbox['x']),
                        'y': round(bbox['y']),
                        'width': round(bbox['width']),
                        'height': round(bbox['height'])
                    }
            except:
                pass

            elements_data.append(attrs)

        except Exception as e:
            continue

    return elements_data