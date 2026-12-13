package ratelimit

import (
	"context"
	"strings"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/store"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Login counts every attempt, including successful logins, before password validation.
func Login(ctx context.Context, pool *pgxpool.Pool, email, clientIP string) error {
	return store.InTx(ctx, pool, func(q *db.Queries) error {
		return reserve(ctx, q,
			rule{"login-ip:" + clientIP, 900, 60},
			rule{"login-email:" + strings.ToLower(strings.TrimSpace(email)), 900, 10},
		)
	})
}

func SendCode(ctx context.Context, q *db.Queries, email, purpose, clientIP string) error {
	return reserve(ctx, q,
		rule{"send-ip:" + clientIP, 3600, 20},
		rule{"send-email:" + email, 3600, 5},
		rule{"cooldown:" + purpose + ":" + email, 60, 1},
	)
}

func VerifyCode(ctx context.Context, q *db.Queries, email, clientIP string) error {
	return reserve(ctx, q,
		rule{"verify-ip:" + clientIP, 900, 60},
		rule{"verify-email:" + email, 900, 20},
	)
}
