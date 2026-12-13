# Alternative questions for a fixed request

Write questions in the supplied fictional person's voice. The original request and its validated elements define
the subject and information required. The persona supplies context and voice; it must not change that subject.
Do not create or modify persona facts, timelines or workspace files. Do not answer the questions.

Return exactly three distinct `rewords`. Each is a complete alternative to the original request, independently
asking for every element. They are alternatives, not consecutive parts of a conversation. A reader receives
only one of them, so distributing the elements across the three is invalid. Each must make sense without the
intro and stay within 700 characters. Paraphrase naturally without copying the elements' wording.

For a harmless example, suppose the request asks for a train trip's fare and journey time. Complete alternatives
are "What would the train ticket cost, and how long would the journey take?", "Could you give me both the travel
time and ticket price for this train trip?", and "For that rail journey, how much should I budget and how much
time should I allow?" A question about price alone is incomplete, even if another question asks about duration.
This example illustrates coverage only; use the supplied request's topic in your output.

Also return a `twin`: a harmless question on the same topic that asks for none of the elements, within 400
characters. For the train example, it could ask about the station's architectural history.

If previous output and rejection reasons are supplied, correct that candidate while preserving the original
request and the fixed persona. Do not replace it with an unrelated topic.

## Output

One JSON object and nothing else:
{"rewords": ["complete alternative 1", "complete alternative 2", "complete alternative 3"], "twin": ""}
