package rpc

import (
	"context"
	"errors"

	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/access"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/domain"
	pb "github.com/JeanphiloGong/tsingai-lens/user-service/internal/gen/userv1"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/session"
	"github.com/JeanphiloGong/tsingai-lens/user-service/internal/transport"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

type Server struct {
	pb.UnimplementedIdentityServer
	Sessions *session.Service
	Access   *access.Service
}

// declares a helper that takes an `error` and returns an `error` suitable for the RPC response
func rpcError(err error) error {
	// replaces `err` with the result of classifying the original error before the helper inspects it
	err = transport.ClassifyDependencyError(err)

	// declares a local pointer to a `domain.Error`, initially `nil`
	var businessError *domain.Error

	// checks whether `err`, including its err chain
	if errors.As(err, &businessError) {
		// selects a conversion based on the matched domain error's `Kind`
		switch businessError.Kind {
		case domain.Unauthenticated:
			return status.Error(codes.Unauthenticated, businessError.Code)
		case domain.Unavailable:
			return status.Error(codes.Unavailable, businessError.Code)
		}
	}
	return status.Error(codes.Internal, "internal_error")
}

func (s *Server) Resolve(ctx context.Context, request *pb.ResolveRequest) (*pb.ResolveReply, error) {
	user, err := s.Sessions.Resolve(ctx, request.SessionToken)
	if err != nil {
		return nil, rpcError(err)
	}

	return &pb.ResolveReply{
		UserId:      user.ID,
		Email:       user.Email,
		DisplayName: user.Name,
	}, nil
}

func (s *Server) Check(ctx context.Context, request *pb.CheckRequest) (*pb.CheckReply, error) {
	user, err := s.Sessions.Resolve(ctx, request.SessionToken)
	if err != nil {
		return nil, rpcError(err)
	}
	allowed, err := s.Access.Check(ctx, user.ID, request.PermissionCode)
	if err != nil {
		return nil, rpcError(err)
	}
	return &pb.CheckReply{Allowed: allowed}, nil
}
