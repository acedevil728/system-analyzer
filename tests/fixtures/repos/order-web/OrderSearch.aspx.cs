using System;
using System.Web.UI;

namespace Company.Order.Web
{
    public partial class OrderSearch : Page
    {
        protected void btnSearch_Click(object sender, EventArgs e)
        {
            string sql = "SELECT ORDER_NO, STATUS, ORDER_DT FROM TB_ORDER WHERE ORDER_DT >= TO_DATE(:fromDt, 'YYYYMMDD')";
            if (ddlStatus.SelectedValue != "")
                sql = sql + " AND STATUS = :status";
            gvOrders.DataSource = Db.Query(sql, new { fromDt = txtFrom.Text, status = ddlStatus.SelectedValue });
            gvOrders.DataBind();
        }
    }
}
