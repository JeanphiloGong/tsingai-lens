package user

import (
	"context"
	"strings"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/credential"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Service struct{ pool *pgxpool.Pool }

func New(pool *pgxpool.Pool) *Service { return &Service{pool: pool} }

// Bootstrap creates the initial local account, before HTTP is exposed.
func (s *Service) Bootstrap(ctx context.Context, email, password string) error {
	if len(password) < 12 || !strings.Contains(email, "@") {
		return domain.ErrInvalid
	}
	encodedPasswordHash, err := credential.HashPassword(password)
	if err != nil {
		return err
	}
	return store.InTx(ctx, s.pool, func(queries *db.Queries) error {
		if err := queries.LockBootstrap(ctx); err != nil {
			return err
		}
		userCount, err := queries.CountUsers(ctx)
		if err != nil {
			return err
		}
		if userCount != 0 {
			return domain.ErrConflict
		}
		return queries.AddUser(ctx, db.AddUserParams{UserID: "user_" + credential.RandomID()[:24], Email: strings.ToLower(strings.TrimSpace(email)), DisplayName: "Administrator", PasswordHash: encodedPasswordHash})
	})
}
