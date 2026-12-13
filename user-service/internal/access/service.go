package access

import (
	"context"
	"errors"
	"fmt"
	"slices"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/session"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Service struct{ pool *pgxpool.Pool }

func New(pool *pgxpool.Pool) *Service { return &Service{pool: pool} }

var ErrAlreadyExists = &domain.Error{Kind: domain.Conflict, Code: "already_exists"}
var ErrInvalidReference = &domain.Error{Kind: domain.InvalidInput, Code: "invalid_reference"}

func (s *Service) Permissions(ctx context.Context, userID string) ([]string, error) {
	return db.New(s.pool).ListPermissions(ctx, userID)
}

func (s *Service) Check(ctx context.Context, userID, code string) (bool, error) {
	codes, err := s.Permissions(ctx, userID)
	return slices.Contains(codes, code), err
}

// WithAdministrator serializes management writes and checks the actor after locking.
func WithAdministrator(ctx context.Context, pool *pgxpool.Pool, token string, apply func(*db.Queries, string) error) error {
	return store.InTx(ctx, pool, func(q *db.Queries) error {
		if err := q.LockAdministration(ctx); err != nil {
			return err
		}
		actor, err := session.LockUser(ctx, q, token)
		if err != nil {
			return err
		}
		codes, err := q.ListPermissions(ctx, actor.UserID)
		if err != nil {
			return err
		}
		if !slices.Contains(codes, "users.manage") {
			return domain.ErrForbidden
		}
		return apply(q, actor.UserID)
	})
}

func catalogWriteError(err error, constraint string) error {
	var databaseError *pgconn.PgError
	if errors.As(err, &databaseError) && databaseError.Code == "23505" && databaseError.ConstraintName == constraint {
		return fmt.Errorf("catalog code: %w: %w", ErrAlreadyExists, err)
	}
	return err
}
