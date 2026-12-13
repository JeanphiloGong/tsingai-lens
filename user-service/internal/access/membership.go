package access

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) GrantUserGroup(ctx context.Context, token, userID, groupCode string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		if _, err = queries.UserByID(ctx, userID); errors.Is(err, pgx.ErrNoRows) {
			return domain.ErrInvalid
		}
		if err != nil {
			return err
		}
		if _, err = queries.GroupByCode(ctx, groupCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if err = queries.GrantGroup(ctx, db.GrantGroupParams{UserID: userID, GroupCode: groupCode}); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "user", userID, "user.group.grant", map[string]any{"group_code": groupCode})
	})
}

func (s *Service) RevokeUserGroup(ctx context.Context, token, userID, groupCode string) error {
	return WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		var err error
		if _, err = queries.UserByID(ctx, userID); errors.Is(err, pgx.ErrNoRows) {
			return domain.ErrInvalid
		}
		if err != nil {
			return err
		}
		if _, err = queries.GroupByCode(ctx, groupCode); errors.Is(err, pgx.ErrNoRows) {
			return ErrInvalidReference
		}
		if err != nil {
			return err
		}
		if err = queries.RevokeGroup(ctx, db.RevokeGroupParams{UserID: userID, GroupCode: groupCode}); err != nil {
			return err
		}
		return PreserveAdministratorAndAudit(ctx, queries, actor, "user", userID, "user.group.revoke", map[string]any{"group_code": groupCode})
	})
}
