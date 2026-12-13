package auth

import (
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/challenge"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/mail"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Config struct {
	RegistrationEnabled bool
	ChallengeSecret     string
	SMTP                mail.SMTPSettings
}

type Service struct {
	pool                *pgxpool.Pool
	registrationEnabled bool
	challenges          *challenge.Service
}

func New(pool *pgxpool.Pool, cfg Config) *Service {
	return &Service{
		pool:                pool,
		registrationEnabled: cfg.RegistrationEnabled,
		challenges:          challenge.New(pool, cfg.ChallengeSecret, cfg.SMTP),
	}
}
