
How we will actually run the first development cycle
1. You → Mistral   
   Give it Prompt 00 and Prompt 02, plus both frozen specifications. Ask it to produce Milestone 1 only.

2. You → Claude
   Give it the same specifications and Mistral's output. Ask for a strict review using Prompt 01.

3. You → Grok   
   Give it the implementation and Claude's findings. Ask it to find independent defects using Prompt 04.

4. Bring the output here   
   I'll reconcile the reviews, decide which changes are actually necessary, and prepare the next implementation batch.
Gemini joins when we start the frontend, not before. That avoids creating a frontend against an API that hasn't been tested.
