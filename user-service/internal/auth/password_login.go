package auth

import (
	"context"
	"errors"
	"strings"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/ratelimit"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/session"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
	"github.com/jackc/pgx/v5"
)

// LoginWithPassword charges the shared limit before taking the account lock.
func (s *Service) LoginWithPassword(ctx context.Context, email, password, clientIP string) (domain.User, string, error) {
	if err := ratelimit.Login(ctx, s.pool, email, clientIP); err != nil {
		return domain.User{}, "", err
	}
	var user domain.User
	var token string
	err := store.InTx(ctx, s.pool, func(q *db.Queries) error {
		row, err := q.UserByEmail(ctx, strings.ToLower(strings.TrimSpace(email)))
		if errors.Is(err, pgx.ErrNoRows) {
			return domain.ErrUnauthenticated
		}
		if err != nil {
			return err
		}
		user = domain.User{ID: row.UserID, Email: row.Email, Name: row.DisplayName, Active: row.Active}
		if !user.CanLogin(credential.PasswordMatches(password, row.PasswordHash)) {
			return domain.ErrUnauthenticated
		}
		token, err = session.Issue(ctx, q, user.ID)
		return err
	})
	if err != nil {
		return domain.User{}, "", err
	}
	return user, token, nil
}
