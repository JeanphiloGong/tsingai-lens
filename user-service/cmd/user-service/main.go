// Command user-service initializes accounts or serves HTTP and mTLS gRPC.
package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/access"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/app"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/auth"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/db"
	pb "github.com/JeanphiloGong/tsingai-lens/user-service/internal/gen/userv1"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/httpapi"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/mail"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/rpc"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/user"
	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
)

func required(key string) string {
	value := os.Getenv(key)
	if value == "" {
		log.Fatalf("missing %s", key)
	}
	return value
}

// declares `main`, the entry point go runs when the executable starts
func main() {
	// creates the context used to coordinate database work and process shutdown.
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)

	// scheducles `cancel()` to run when `main` returns
	defer cancel()

	// creates the PostgreSQL connection pool that the service will use
	pool, err := pgxpool.New(ctx, required("USER_DATABASE_URL"))
	if err != nil {
		log.Fatal("invalid database configuration")
	}
	defer pool.Close()

	// checks database connectivity before either bootstrapping or serving requests
	if err = pool.Ping(ctx); err != nil {
		log.Fatal("database unavailable")
	}

	// Neither initialization command needs SMTP or listener credentials.
	if len(os.Args) == 2 && os.Args[1] == "bootstrap" {
		if err = user.New(pool).Bootstrap(ctx, required("BOOTSTRAP_EMAIL"), required("BOOTSTRAP_PASSWORD")); err != nil {
			log.Fatal(err)
		}
		return
	}

	if len(os.Args) == 2 && os.Args[1] == "grant-initial-admin" {
		if err = access.New(pool).InitializeAdmin(ctx, required("BOOTSTRAP_EMAIL")); err != nil {
			log.Fatal(err)
		}
		return
	}

	var cfg auth.Config
	if os.Getenv("REGISTRATION_ENABLED") == "true" {
		cfg.RegistrationEnabled = true
		cfg.ChallengeSecret = required("CHALLENGE_SECRET")
		if len(cfg.ChallengeSecret) < 32 {
			log.Fatal("CHALLENGE_SECRET needs at least 32 bytes")
		}
		smtpTLSMode := os.Getenv("SMTP_TLS_MODE")
		if smtpTLSMode == "" {
			smtpTLSMode = "starttls"
		}
		cfg.SMTP = mail.SMTPSettings{
			Address:  required("SMTP_ADDR"),
			From:     required("SMTP_FROM"),
			Username: os.Getenv("SMTP_USER"),
			Password: os.Getenv("SMTP_PASSWORD"),
			TLSMode:  smtpTLSMode,
		}
		administrators, err := db.New(pool).CountAdmins(ctx)
		if err != nil {
			log.Fatal(err)
		}
		if administrators == 0 {
			log.Fatal("initialize administrator before enabling registration")
		}
	}

	modules := app.New(pool, cfg)

	// loads the certificate and matching private key that the gRPC server will present during TLS handshakes
	serverCert, err := tls.LoadX509KeyPair(required("RPC_CERT"), required("RPC_KEY"))

	// checks whether loading the server certificate and key failed
	if err != nil {
		log.Fatal(err)
	}

	// reads the configured client CA file so its certificates can be added to the trust pool
	caPEM, err := os.ReadFile(required("RPC_CA"))

	// checks whether reading the CA file failed.
	if err != nil {
		log.Fatal(err)
	}

	// creates an initially empty certificate pool to hold the CAs used for client-certificate verification
	clientCAs := x509.NewCertPool()

	// attempts to add certificates from the file bytes to `clientAs` and rejects the configuration if none can be parsed successfully
	if !clientCAs.AppendCertsFromPEM(caPEM) {
		log.Fatal("invalid CA")
	}

	// construts the gRPC server with TLS transport credentials
	rpcServer := grpc.NewServer(
		// &tls.Config creates a TLS configuation and passes a pointer to it
		grpc.Creds(credentials.NewTLS(&tls.Config{
			// set TLS 1.3 as the minimum accepted protocol version
			MinVersion: tls.VersionTLS13,
			// creates a slice containing the certificate and private key loaded earlier
			Certificates: []tls.Certificate{
				serverCert,
			},
			// supplies the pool used to verify client certificates
			ClientCAs: clientCAs,
			// requires clients to present a certificated and requires that certificate
			ClientAuth: tls.RequireAndVerifyClientCert,
		})),
	)
	pb.RegisterIdentityServer(rpcServer, &rpc.Server{Sessions: modules.Sessions, Access: modules.Access})

	// opens the network endpoint on which the gRPC server will accept connections
	listener, err := net.Listen("tcp", required("RPC_ADDR"))

	// checks whether the TCP listener could be created
	if err != nil {
		log.Fatal(err)
	}

	// starts an anonymous function in a new goroutine
	go func() {
		if err := rpcServer.Serve(listener); err != nil {
			log.Print(err)
			cancel()
		}
	}()

	// schedules `rpcServerStop()` to run when `main` returns normally or unwinds through a panic
	defer rpcServer.Stop()

	// constructs the HTTP server used when bootstrap mode was not selected.
	server := &http.Server{
		Addr:              required("HTTP_ADDR"),
		Handler:           httpapi.Router(modules, required("BROWSER_ORIGIN"), os.Getenv("COOKIE_SECURE") != "false", os.Getenv("TRUSTED_PROXY_IP")),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      15 * time.Second,
	}

	go func() {
		if err := server.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Print(err)
			cancel()
		}
	}()
	// blocks the main goroutine until `ctx` is canceled
	<-ctx.Done()

	// creates a separate context for the shudown attempt, with a five-second deadline.
	shutdown, stop := context.WithTimeout(context.Background(), 5*time.Second)
	defer stop()
	if err := server.Shutdown(shutdown); err != nil {
		log.Print("HTTP shutdown did not finish: ", err)
	}

}
