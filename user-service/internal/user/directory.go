package user

import (
	"context"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
)

func (s *Service) ListUsers(ctx context.Context, limit, offset int64) ([]db.UsersPageRow, int64, error) {
	q := db.New(s.pool)
	rows, err := q.UsersPage(ctx, db.UsersPageParams{PageLimit: limit, PageOffset: offset})
	if err != nil {
		return nil, 0, err
	}
	total, err := q.CountUsers(ctx)
	return rows, total, err
}
