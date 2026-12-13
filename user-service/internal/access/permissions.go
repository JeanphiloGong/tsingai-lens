package access

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) CreatePermission(ctx context.Context, token, code, name, description string) (db.Permission, error) {
	var item db.Permission
	err := WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		item, err = queries.AddPermission(ctx, db.AddPermissionParams{Code: code, Name: name, Description: description})
		if err != nil {
			return catalogWriteError(err, "permissions_pkey")
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "permission", code, "permission.create", map[string]any{"name": name, "description": description})
	})
	return item, err
}

func (s *Service) UpdatePermission(ctx context.Context, token, code string, name, description *string) (db.Permission, error) {
	var item db.Permission
	err := WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		item, err = queries.PermissionByCode(ctx, code)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		details := map[string]any{}
		if name != nil {
			item.Name = *name
			details["name"] = *name
		}
		if description != nil {
			item.Description = *description
			details["description"] = *description
		}
		item, err = queries.UpdatePermission(ctx, db.UpdatePermissionParams{Code: code, Name: item.Name, Description: item.Description})
		if err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "permission", code, "permission.update", details)
	})
	return item, err
}

func (s *Service) DeletePermission(ctx context.Context, token, code string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		item, err := queries.PermissionByCode(ctx, code)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if item.IsSystem {
			return domain.ErrForbidden
		}
		count, err := queries.CountPermissionGroups(ctx, code)
		if err != nil {
			return err
		}
		if count > 0 {
			return domain.ErrConflict
		}
		if err = queries.DeletePermission(ctx, code); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "permission", code, "permission.delete", map[string]any{})
	})
}
