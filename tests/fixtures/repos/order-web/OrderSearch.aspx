<%@ Page Language="C#" AutoEventWireup="true" CodeBehind="OrderSearch.aspx.cs" Inherits="Company.Order.Web.OrderSearch" Title="주문 조회" %>
<html>
<body>
    <form id="form1" runat="server">
        <asp:DropDownList ID="ddlStatus" runat="server" />
        <asp:Button ID="btnSearch" runat="server" Text="조회" OnClick="btnSearch_Click" />
        <asp:GridView ID="gvOrders" runat="server" />
    </form>
</body>
</html>
