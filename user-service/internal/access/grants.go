package access

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/jackc/pgx/v5"
)

func (s *Service) GrantGroupPermission(ctx context.Context, token, groupCode, permissionCode string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		if _, err = queries.GroupByCode(ctx, groupCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if _, err = queries.PermissionByCode(ctx, permissionCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if err = queries.GrantPermission(ctx, db.GrantPermissionParams{GroupCode: groupCode, PermissionCode: permissionCode}); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "group", groupCode, "group.permission.grant", map[string]any{"permission_code": permissionCode})
	})
}

func (s *Service) RevokeGroupPermission(ctx context.Context, token, groupCode, permissionCode string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		if _, err = queries.GroupByCode(ctx, groupCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if _, err = queries.PermissionByCode(ctx, permissionCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if err = queries.RevokePermission(ctx, db.RevokePermissionParams{GroupCode: groupCode, PermissionCode: permissionCode}); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "group", groupCode, "group.permission.revoke", map[string]any{"permission_code": permissionCode})
	})
}
