package access

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) CreateGroup(ctx context.Context, token, code, name, description string) (db.Group, error) {
	var item db.Group
	err := WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		item, err = queries.AddGroup(ctx, db.AddGroupParams{Code: code, Name: name, Description: description})
		if err != nil {
			return catalogWriteError(err, "groups_pkey")
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "group", code, "group.create", map[string]any{"name": name, "description": description})
	})
	return item, err
}

func (s *Service) UpdateGroup(ctx context.Context, token, code string, name, description *string) (db.Group, error) {
	var item db.Group
	err := WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		item, err = queries.GroupByCode(ctx, code)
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
		item, err = queries.UpdateGroup(ctx, db.UpdateGroupParams{Code: code, Name: item.Name, Description: item.Description})
		if err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "group", code, "group.update", details)
	})
	return item, err
}

func (s *Service) DeleteGroup(ctx context.Context, token, code string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		item, err := queries.GroupByCode(ctx, code)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if item.IsSystem {
			return domain.ErrForbidden
		}
		count, err := queries.CountGroupUsers(ctx, code)
		if err != nil {
			return err
		}
		if count > 0 {
			return domain.ErrConflict
		}
		if err = queries.RemoveGroupPermissions(ctx, code); err != nil {
			return err
		}
		if err = queries.DeleteGroup(ctx, code); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "group", code, "group.delete", map[string]any{})
	})
}
