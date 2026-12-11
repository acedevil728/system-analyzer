using System;
using System.Data;

// 주문 이력 조회 저장소 (이 파일은 CP949 인코딩)
namespace Company.Order.Repositories
{
    public class OrderHistoryRepository : RepositoryBase
    {
        public DataTable GetHistory(string orderNo, string fromDt, string status)
        {
            var sql = @"SELECT H.ORDER_NO, H.SEQ, H.STATUS, H.CHG_USER, H.CHG_DT
                          FROM TB_ORDER_HIST H
                         WHERE H.ORDER_NO = :orderNo ";
            if (!string.IsNullOrEmpty(fromDt))
                sql += " AND H.CHG_DT >= TO_DATE(:fromDt, 'YYYYMMDD') ";
            if (!string.IsNullOrEmpty(status))
            {
                sql += " AND H.STATUS = :status ";
            }
            sql += " ORDER BY H.SEQ DESC";
            Logger.Info($"이력 조회 orderNo={orderNo}");
            return Query(sql, new { orderNo, fromDt, status });
        }

        public DataTable GetStatusCodes()
        {
            const string sql = "SELECT CODE, CODE_NM FROM TB_COMM_CODE WHERE GRP_CD = 'ORD_STATUS'";
            return Query(sql);
        }
    }
}
