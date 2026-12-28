package it.gov.pagopa.afm.calculator.service;

import com.azure.data.tables.TableClient;
import com.azure.data.tables.models.TableEntity;
import com.fasterxml.jackson.databind.ObjectMapper;
import it.gov.pagopa.afm.calculator.entity.IssuerRangeEntity;
import it.gov.pagopa.afm.calculator.exception.AppError;
import it.gov.pagopa.afm.calculator.exception.AppException;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.cache.annotation.Cacheable;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;

@Service
@Slf4j
public class IssuersService {

    private final TableClient tableClient;
    private final ObjectMapper objectMapper;

    @Autowired
    public IssuersService(TableClient tableClient, ObjectMapper objectMapper) {
        this.tableClient = tableClient;
        this.objectMapper = objectMapper;
    }

    @Cacheable(value = "issuerRangeTable", unless = "#result == null")
    public List<IssuerRangeEntity> getIssuerRangeTableCached() {
        List<IssuerRangeEntity> issuers = new ArrayList<>();

        for (TableEntity entity : tableClient.listEntities()) {
            issuers.add(deserializeIssuerRangeEntity(entity));
        }

        return issuers;
    }

    IssuerRangeEntity deserializeIssuerRangeEntity(TableEntity entity) {
        String rowKey = entity.getRowKey();
        try {
            IssuerRangeEntity issuer = objectMapper.convertValue(
                    entity.getProperties(), IssuerRangeEntity.class);
            validateIssuerRange(rowKey, issuer);
            return issuer;
        } catch (IllegalArgumentException exception) {
            throw new AppException(
                    AppError.ISSUER_RANGE_TABLE_CONFIGURATION_ERROR,
                    exception,
                    rowKey);
        }
    }

    private void validateIssuerRange(String rowKey, IssuerRangeEntity issuer) {
        if (issuer == null
                || issuer.getLowRange() == null
                || issuer.getHighRange() == null
                || issuer.getAbi() == null
                || issuer.getAbi().isBlank()) {
            throw new AppException(
                    AppError.ISSUER_RANGE_TABLE_CONFIGURATION_ERROR,
                    rowKey);
        }

        if (issuer.getLowRange() < 0
                || issuer.getHighRange() < 0
                || issuer.getLowRange() > issuer.getHighRange()) {
            throw new AppException(
                    AppError.ISSUER_RANGE_TABLE_CONFIGURATION_ERROR,
                    rowKey);
        }
    }
}
