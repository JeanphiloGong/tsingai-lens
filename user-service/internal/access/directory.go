package access

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	"github.com/jackc/pgx/v5"
)

func (s *Service) ListGroups(ctx context.Context, limit, offset int64) ([]db.Group, int64, error) {
	q := db.New(s.pool)

	rows, err := q.GroupsPage(ctx, db.GroupsPageParams{PageLimit: limit, PageOffset: offset})
	if err != nil {
		return nil, 0, err
	}
	total, err := q.CountGroups(ctx)
	return rows, total, err
}

func (s *Service) ListPermissions(ctx context.Context, limit, offset int64) ([]db.Permission, int64, error) {
	q := db.New(s.pool)

	rows, err := q.PermissionsPage(ctx, db.PermissionsPageParams{PageLimit: limit, PageOffset: offset})
	if err != nil {
		return nil, 0, err
	}
	total, err := q.CountPermissions(ctx)
	return rows, total, err
}

func (s *Service) ListGroupPermissions(ctx context.Context, code string, limit, offset int64) ([]db.Permission, int64, error) {
	q := db.New(s.pool)
	if _, err := q.GroupByCode(ctx, code); err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, 0, ErrInvalidReference
		}
		return nil, 0, err
	}
	rows, err := q.GroupPermissionsPage(ctx, db.GroupPermissionsPageParams{GroupCode: code, PageLimit: limit, PageOffset: offset})
	if err != nil {
		return nil, 0, err
	}
	total, err := q.CountGroupPermissions(ctx, code)
	return rows, total, err
}

func (s *Service) ListUserGroups(ctx context.Context, userID string, limit, offset int64) ([]db.Group, int64, error) {
	q := db.New(s.pool)
	if _, err := q.UserByID(ctx, userID); err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, 0, domain.ErrInvalid
		}
		return nil, 0, err
	}
	rows, err := q.UserGroupsPage(ctx, db.UserGroupsPageParams{UserID: userID, PageLimit: limit, PageOffset: offset})
	if err != nil {
		return nil, 0, err
	}
	total, err := q.CountUserGroups(ctx, userID)
	return rows, total, err
}
