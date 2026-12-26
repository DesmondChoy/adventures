-- Commit the replacement and the retirement of prior saves together. An
-- acknowledgement can be lost after commit, so retrying an ID is read-only.
CREATE FUNCTION public.start_adventure(adventure jsonb)
RETURNS TABLE (id uuid)
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = ''
AS $$
DECLARE
    incoming public.adventures := jsonb_populate_record(NULL::public.adventures, adventure);
BEGIN
    IF incoming.is_complete IS DISTINCT FROM false THEN
        RAISE EXCEPTION 'A new adventure must be incomplete';
    END IF;
    incoming.id := coalesce(incoming.id, gen_random_uuid());

    -- Serialize starts for the same owner, including the first two when there
    -- is no prior row to lock. The lock is released on commit or rollback.
    IF incoming.user_id IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(incoming.user_id::text, 0));
    END IF;
    INSERT INTO public.adventures (
        id, user_id, state_data, story_category, lesson_topic,
        completed_chapter_count, client_uuid, environment
    ) VALUES (
        incoming.id, incoming.user_id, incoming.state_data, incoming.story_category,
        incoming.lesson_topic, incoming.completed_chapter_count, incoming.client_uuid,
        incoming.environment
    )
    ON CONFLICT ON CONSTRAINT adventures_pkey DO NOTHING;

    IF FOUND THEN
        -- A guest without an authenticated owner cannot retire any other save.
        IF incoming.user_id IS NOT NULL THEN
            UPDATE public.adventures AS prior
            SET is_complete = true
            WHERE prior.user_id = incoming.user_id AND NOT prior.is_complete
              AND prior.id <> incoming.id;
        END IF;
    ELSIF NOT EXISTS (
        SELECT 1 FROM public.adventures AS saved
        WHERE saved.id = incoming.id
          AND saved.user_id IS NOT DISTINCT FROM incoming.user_id
          AND NOT saved.is_complete AND saved.state_data = incoming.state_data
          AND saved.story_category IS NOT DISTINCT FROM incoming.story_category
          AND saved.lesson_topic IS NOT DISTINCT FROM incoming.lesson_topic
          AND saved.client_uuid IS NOT DISTINCT FROM incoming.client_uuid
          AND saved.completed_chapter_count IS NOT DISTINCT FROM incoming.completed_chapter_count
    ) THEN
        -- A late retry must never revive a retired save, overwrite progress,
        -- take ownership of someone else's ID, or retire a newer adventure.
        RAISE EXCEPTION 'Adventure creation conflict';
    END IF;

    RETURN QUERY SELECT incoming.id;
END;
$$;

REVOKE ALL ON FUNCTION public.start_adventure(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.start_adventure(jsonb) TO service_role;
