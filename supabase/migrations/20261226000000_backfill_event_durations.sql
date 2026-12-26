-- Include measured choices in the window so a gap starts at the nearest choice.
WITH choices AS (
    SELECT id,
           EXTRACT(EPOCH FROM (
               "timestamp" - LAG("timestamp") OVER (
                   PARTITION BY adventure_id ORDER BY "timestamp", id
               )
           )) AS elapsed
    FROM public.telemetry_events
    WHERE event_name = 'choice_made' AND adventure_id IS NOT NULL
)
UPDATE public.telemetry_events AS event
SET event_duration_seconds = choices.elapsed
FROM choices
WHERE event.id = choices.id
  AND event.event_duration_seconds IS NULL
  AND choices.elapsed < 3600;
