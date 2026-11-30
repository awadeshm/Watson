-- calendar.link used to link by iCalUID, which recurring instances share: one
-- meeting got attached to a whole series (future instances too). Clear the links;
-- the scheduler relinks per instance (iCalUID + start) on its next pass.
UPDATE calendar_events SET meeting_id = NULL;
