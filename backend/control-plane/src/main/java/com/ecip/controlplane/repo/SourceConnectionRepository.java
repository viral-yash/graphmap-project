package com.ecip.controlplane.repo;

import com.ecip.controlplane.domain.SourceConnection;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface SourceConnectionRepository extends JpaRepository<SourceConnection, String> {
    List<SourceConnection> findByTenantIdAndProjectIdOrderByCreatedAtDesc(String tenantId, String projectId);
}
