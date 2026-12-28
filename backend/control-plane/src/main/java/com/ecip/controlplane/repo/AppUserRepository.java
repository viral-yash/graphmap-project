package com.ecip.controlplane.repo;

import com.ecip.controlplane.domain.AppUser;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.Optional;

public interface AppUserRepository extends JpaRepository<AppUser, String> {
    Optional<AppUser> findByEmailNormalized(String emailNormalized);
}
