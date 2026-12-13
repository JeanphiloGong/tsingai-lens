package app

import (
	"context"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/access"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/session"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/user"
	"github.com/jackc/pgx/v5/pgxpool"
)

// Modules wires one deployment. Business packages never depend on this container.
type Modules struct {
	Auth     *auth.Service
	Users    *user.Service
	Sessions *session.Service
	Access   *access.Service
	Ping     func(context.Context) error
}

func New(pool *pgxpool.Pool, cfg auth.Config) *Modules {
	return &Modules{
		Auth:     auth.New(pool, cfg),
		Users:    user.New(pool),
		Sessions: session.New(pool),
		Access:   access.New(pool),
		Ping:     pool.Ping,
	}
}
