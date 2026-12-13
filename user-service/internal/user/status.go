package user

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/access"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) UpdateUserStatus(ctx context.Context, token, userID string, active bool) (domain.User, error) {
	var user domain.User
	err := access.WithAdministrator(ctx, s.pool, token, func(queries *db.Queries, actor string) error {
		row, err := queries.UserByID(ctx, userID)
		if errors.Is(err, pgx.ErrNoRows) {
			return domain.ErrInvalid
		}
		if err != nil {
			return err
		}
		if err = queries.SetActive(ctx, db.SetActiveParams{UserID: userID, Active: active}); err != nil {
			return err
		}
		if !active {
			if err = queries.RevokeUser(ctx, userID); err != nil {
				return err
			}
		}
		user = domain.User{ID: row.UserID, Email: row.Email, Name: row.DisplayName, Active: active}
		return access.PreserveAdministratorAndAudit(ctx, queries, actor, "user", userID, "user.status.update", map[string]any{"active": active})
	})
	return user, err
}
