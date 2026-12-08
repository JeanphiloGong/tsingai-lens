-- +goose Up
INSERT INTO permissions (code, name, description, is_system)
VALUES
    ('training_data.read', 'Training data review', 'Read the global SFT candidate workbench', true),
    ('training_data.export', 'Training data export', 'Create and download SFT dataset exports', true)
ON CONFLICT (code) DO NOTHING;

INSERT INTO group_permissions (group_code, permission_code)
VALUES
    ('publisher', 'training_data.read'),
    ('publisher', 'training_data.export')
ON CONFLICT DO NOTHING;

-- +goose Down
-- +goose StatementBegin
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM group_permissions
        WHERE permission_code IN ('training_data.read', 'training_data.export')
          AND group_code <> 'publisher'
    ) THEN
        RAISE EXCEPTION 'Remove custom training-data permission assignments explicitly before downgrade';
    END IF;
END $$;
-- +goose StatementEnd
DELETE FROM group_permissions
WHERE group_code = 'publisher'
  AND permission_code IN ('training_data.read', 'training_data.export');
DELETE FROM permissions
WHERE code IN ('training_data.read', 'training_data.export');
