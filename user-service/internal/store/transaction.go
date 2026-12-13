package store

import (
	"context"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/jackc/pgx/v5/pgxpool"
)

// InTx gives all participating modules queries bound to the same transaction.
func InTx(ctx context.Context, pool *pgxpool.Pool, runQueries func(*db.Queries) error) error {
	tx, err := pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if err = runQueries(db.New(tx)); err != nil {
		return err
	}
	return tx.Commit(ctx)
}
